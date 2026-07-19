"""旧问题账本显式重建的预演、归档和幂等保护。"""

import asyncio
from datetime import UTC, datetime
from pathlib import Path

import pytest
from typer.testing import CliRunner

from novel2script.application.analyze import AnalyzeService
from novel2script.application.approval import ApprovalService
from novel2script.application.artifacts import load_current_draft
from novel2script.application.continuity import ContinuityService
from novel2script.application.draft import DraftService
from novel2script.application.ingest import IngestService
from novel2script.application.issue_migration import IssueLedgerMigrationService
from novel2script.application.issues import IssueLedgerService
from novel2script.application.outline import OutlineService
from novel2script.application.planning import PlanningService
from novel2script.application.review import ReviewService
from novel2script.cli import app
from novel2script.domain.cache_migration import LegacyArtifactStamp
from novel2script.domain.quality import QualityPassReport
from novel2script.domain.revision import IssueLedgerRebuildPlan
from novel2script.domain.screenplay import ReviewIssue
from novel2script.errors import Novel2ScriptError
from novel2script.infrastructure.cache import stamp_path
from novel2script.infrastructure.json_store import read_model, write_model
from novel2script.infrastructure.project import initialize_project
from tests.fakes import FakeGenerator

runner = CliRunner()


def test_rebuild_dry_run_archives_legacy_and_adopts_current_quality(tmp_path) -> None:
    context, generator = _prepared_project(tmp_path)
    asyncio.run(ReviewService(context, generator).run(1))
    draft, _, _ = load_current_draft(context, 1)
    ledger_service = IssueLedgerService(context, 1)
    legacy = ledger_service.load()
    maximum = max(int(item.issue.issue_id.rsplit("-", 1)[-1]) for item in legacy.entries)
    legacy.schema_version = 1
    legacy.current_epoch = 3
    legacy.scope_states = {}
    for entry in legacy.entries:
        entry.signature = ""
        entry.scope_key = ""
        entry.first_seen_epoch = 0
        entry.last_seen_epoch = 0
    write_model(ledger_service.path, legacy)
    quality_path = context.paths.artifact("reviews", "film-01.dialogue.json")
    write_model(
        quality_path,
        QualityPassReport(
            film_number=1,
            mode="dialogue",
            checked_at=datetime.now(UTC),
            assessment="对白需要区分。",
            issues=[
                ReviewIssue(
                    severity="warning",
                    category="dialogue",
                    scene_id=draft.scenes[0].scene_id,
                    description="两位角色的语气相同。",
                    suggested_fix="区分句式。",
                )
            ],
        ),
    )
    legacy_bytes = ledger_service.path.read_bytes()
    service = IssueLedgerMigrationService(context, 1)
    reviews = context.paths.artifact("reviews")
    before_preview = {
        path.relative_to(reviews): path.read_bytes()
        for path in reviews.rglob("*")
        if path.is_file()
    }

    preview = service.plan()

    assert preview.applied is False
    assert preview.previous_entry_count == len(legacy.entries)
    assert preview.adopted_scopes == ["quality:dialogue"]
    assert not (context.paths.artifact("reviews", "film-01.issues.rebuild.json")).exists()
    assert {
        path.relative_to(reviews): path.read_bytes()
        for path in reviews.rglob("*")
        if path.is_file()
    } == before_preview

    dry_run = runner.invoke(
        app,
        ["--project", str(context.paths.root), "issue-rebuild", "--film", "1"],
    )
    applied_command = runner.invoke(
        app,
        [
            "--project",
            str(context.paths.root),
            "issue-rebuild",
            "--film",
            "1",
            "--apply",
            "--reason",
            "升级精确身份与检查范围",
        ],
    )
    audit_path = context.paths.artifact("reviews", "film-01.issues.rebuild.json")
    applied = read_model(audit_path, IssueLedgerRebuildPlan)
    rebuilt = ledger_service.load()

    assert dry_run.exit_code == 0
    assert "预演" in dry_run.stdout
    assert applied_command.exit_code == 0
    assert "已应用" in applied_command.stdout
    assert applied.applied is True
    assert rebuilt.current_epoch == 4
    assert rebuilt.previous_ledger_fingerprint == preview.previous_ledger_fingerprint
    assert rebuilt.next_issue_number > maximum
    assert ledger_service.completed_scopes(rebuilt) == ["quality:dialogue"]
    assert len(ledger_service.current_issues(rebuilt)) == 1
    assert Path(applied.archive_path).read_bytes() == legacy_bytes
    with pytest.raises(Novel2ScriptError, match="无需重复重建"):
        service.apply("不应重复")


def test_rebuild_leaves_legacy_review_stamp_stale_until_fresh_review(tmp_path) -> None:
    context, generator = _prepared_project(tmp_path)
    asyncio.run(ReviewService(context, generator).run(1))
    report_path = context.paths.artifact("reviews", "film-01.json")
    metadata = stamp_path(report_path)
    legacy = LegacyArtifactStamp(
        input_fingerprint="a" * 64,
        prompt_version="2.0.0",
        model_id=context.config.model.model_id,
        created_at=datetime.now(UTC),
    )
    write_model(metadata, legacy)
    ledger = IssueLedgerService(context, 1).load()
    ledger.schema_version = 1
    write_model(IssueLedgerService(context, 1).path, ledger)

    result = IssueLedgerMigrationService(context, 1).apply("迁移旧审查戳")

    assert result.applied is True
    assert read_model(metadata, LegacyArtifactStamp) == legacy


def test_rebuild_recovers_when_ledger_was_written_before_audit(
    tmp_path,
    monkeypatch,
) -> None:
    context, generator = _prepared_project(tmp_path)
    asyncio.run(ReviewService(context, generator).run(1))
    service = IssueLedgerMigrationService(context, 1)
    ledger_service = IssueLedgerService(context, 1)
    legacy = ledger_service.load()
    legacy.schema_version = 1
    write_model(ledger_service.path, legacy)
    original = service._materialize_report
    monkeypatch.setattr(
        service, "_materialize_report", lambda _ledger: (_ for _ in ()).throw(RuntimeError("中断"))
    )

    with pytest.raises(RuntimeError, match="中断"):
        service.apply("恢复同一迁移")

    monkeypatch.setattr(service, "_materialize_report", original)
    recovered = service.apply("恢复同一迁移")

    assert recovered.applied is True
    assert recovered.previous_entry_count == len(legacy.entries)
    assert context.paths.artifact("reviews", "film-01.issues.rebuild.json").is_file()


def _prepared_project(tmp_path):
    source = tmp_path / "原著.txt"
    source.write_text(
        "第一章 出发\n林舟离开故乡。\n\n第二章 归来\n林舟带着真相回来。",
        encoding="utf-8",
    )
    context = initialize_project(tmp_path / "迁移项目", "账本迁移")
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
