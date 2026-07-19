"""严格锁稿验收、豁免审计和自动批准边界测试。"""

import asyncio
from datetime import UTC, datetime

import pytest

from novel2script.application.analyze import AnalyzeService
from novel2script.application.approval import ApprovalService
from novel2script.application.artifacts import load_current_draft
from novel2script.application.continuity import ContinuityService
from novel2script.application.draft import DraftService
from novel2script.application.export import ExportService
from novel2script.application.ingest import IngestService
from novel2script.application.issues import IssueLedgerService
from novel2script.application.lock import ScriptLockService
from novel2script.application.outline import OutlineService
from novel2script.application.planning import PlanningService
from novel2script.application.review import ReviewService
from novel2script.application.revise import RevisionService
from novel2script.application.runner import PipelineRunner
from novel2script.application.voice import VoiceBibleService
from novel2script.domain.quality import QualityPassReport
from novel2script.domain.screenplay import ActionBlock
from novel2script.errors import Novel2ScriptError
from novel2script.infrastructure.cache import refresh_stamp
from novel2script.infrastructure.json_store import write_model
from novel2script.infrastructure.project import initialize_project
from tests.fakes import FakeGenerator


def test_lock_blocks_open_errors_and_records_explicit_waiver(tmp_path) -> None:
    context, generator = _prepared_project(tmp_path)
    asyncio.run(ReviewService(context, generator).run(1))
    locks = ScriptLockService(context)
    ledger = IssueLedgerService(context, 1).load()
    error_id = next(
        entry.issue.issue_id for entry in ledger.entries if entry.issue.severity == "error"
    )
    IssueLedgerService(context, 1).set_status(error_id, "regressed")

    with pytest.raises(Novel2ScriptError, match="未通过锁稿验收"):
        locks.lock(1)
    with pytest.raises(Novel2ScriptError, match="不能生成最终交付"):
        ExportService(context).run(1, "fountain")
    working = ExportService(context).run(1, "fountain", working=True)
    assert working.name == "film-01-working.fountain"

    record = locks.lock(1, "制片会议决定", "测试样片先保留篇幅风险")
    final = ExportService(context).run(1, "fountain")
    acceptance = locks.evaluate(1)
    assert record.quality_waived is True
    assert record.waiver_reason == "测试样片先保留篇幅风险"
    assert acceptance.passed is False
    assert error_id in acceptance.blocking_issue_ids
    assert acceptance.blockers
    tracked = [
        context.paths.artifact("locks", "film-01.acceptance.json"),
        context.paths.artifact("metrics", "film-01.length.json"),
        context.paths.output / "reports" / "film-01-length.md",
    ]
    before = {path: path.read_bytes() for path in tracked}
    assert locks.require_current(1) == record
    assert {path: path.read_bytes() for path in tracked} == before
    assert final.name == "film-01-final.fountain"


def test_latest_revision_must_be_reviewed_before_lock(tmp_path) -> None:
    context, generator = _prepared_project(tmp_path)
    asyncio.run(ReviewService(context, generator).run(1))
    asyncio.run(RevisionService(context, generator).run(1))

    with pytest.raises(Novel2ScriptError, match="审查报告不存在或已过期"):
        ScriptLockService(context).lock(1, override_reason="不能绕过审查新鲜度")


def test_existing_optional_quality_scope_must_be_current_and_cannot_be_waived(
    tmp_path,
) -> None:
    context, generator = _prepared_project(tmp_path)
    asyncio.run(ReviewService(context, generator).run(1))
    write_model(
        context.paths.artifact("reviews", "film-01.dialogue.json"),
        QualityPassReport(
            film_number=1,
            mode="dialogue",
            checked_at=datetime.now(UTC),
            assessment="专项报告存在，但尚未并入当前账本。",
        ),
    )
    locks = ScriptLockService(context)

    acceptance = locks.evaluate(1)

    assert acceptance.ledger_epoch == 1
    assert acceptance.stale_scopes == ["quality:dialogue"]
    assert acceptance.integrity_blockers
    with pytest.raises(Novel2ScriptError, match="不能通过人工豁免"):
        locks.lock(1, override_reason="也不能跳过范围完整性")


def test_auto_approve_still_pauses_for_manual_lock_on_compliant_draft(tmp_path) -> None:
    context, generator = _prepared_project(tmp_path)
    asyncio.run(VoiceBibleService(context, generator).run())
    for film_number in (1, 2):
        asyncio.run(DraftService(context, generator).run(film_number))
    for film_number in (1, 2):
        draft, _, _ = load_current_draft(context, film_number)
        for scene in draft.scenes:
            scene.blocks = [ActionBlock(text="行" * 4_540)]
            scene.estimated_minutes = 20
        draft_path = context.paths.artifact("drafts", f"film-{film_number:02d}.json")
        write_model(draft_path, draft)
        refresh_stamp(draft_path)
        asyncio.run(ReviewService(context, generator).run(film_number))
        ledger = IssueLedgerService(context, film_number).load()
        for entry in ledger.entries:
            if entry.issue.severity == "error":
                IssueLedgerService(context, film_number).set_status(
                    entry.issue.issue_id,
                    "accepted",
                )

    result = asyncio.run(
        PipelineRunner(context, generator).run(
            films=2,
            runtime=110,
            auto_approve=True,
            revision_rounds=1,
        )
    )

    assert result.status == "paused"
    assert "lock --film 1" in result.next_command
    assert ScriptLockService(context).current(1) is None
    record = ScriptLockService(context).lock(1, "人工确认验收")
    assert record.quality_waived is False


def _prepared_project(tmp_path):
    root = tmp_path / "锁稿项目"
    source = tmp_path / "原著.txt"
    source.write_text(
        "第一章 出发\n林舟离开故乡。\n\n第二章 归来\n林舟带着真相回来。",
        encoding="utf-8",
    )
    context = initialize_project(root, "锁稿项目")
    generator = FakeGenerator()
    IngestService(context).run(source)
    asyncio.run(AnalyzeService(context, generator).run())
    asyncio.run(PlanningService(context, generator).run(films=2, runtime=110))
    PlanningService(context).approve("candidate-01")
    asyncio.run(OutlineService(context, generator).run())
    for film_number in (1, 2):
        ApprovalService(context).approve(film_number, "treatment")
        ApprovalService(context).approve(film_number, "scene_cards")
    asyncio.run(ContinuityService(context, generator).run())
    asyncio.run(DraftService(context, generator).run(1))
    return context, generator
