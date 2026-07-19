"""修订必须基于最新版本，并能从中断恢复、比较和回滚。"""

import asyncio

import pytest

from novel2script.application.analyze import AnalyzeService
from novel2script.application.approval import ApprovalService
from novel2script.application.artifacts import load_current_draft
from novel2script.application.continuity import ContinuityService
from novel2script.application.draft import DraftService
from novel2script.application.ingest import IngestService
from novel2script.application.lock import ScriptLockService
from novel2script.application.outline import OutlineService
from novel2script.application.planning import PlanningService
from novel2script.application.review import ReviewService
from novel2script.application.revise import RevisionService
from novel2script.errors import Novel2ScriptError
from novel2script.infrastructure.cache import refresh_stamp
from novel2script.infrastructure.json_store import write_model
from novel2script.infrastructure.project import initialize_project
from tests.fakes import FakeGenerator


def test_revision_chain_recovers_and_uses_latest_scene(tmp_path) -> None:
    context, generator = _prepared_project(tmp_path)
    initial = asyncio.run(DraftService(context, generator).run(1)).model_copy(deep=True)
    asyncio.run(ReviewService(context, generator).run(1))
    ScriptLockService(context).lock(1, "测试锁稿", "短篇测试夹具不满足长片篇幅")
    with pytest.raises(Novel2ScriptError, match="已经锁稿"):
        asyncio.run(DraftService(context, generator).run(1, force=True))
    service = RevisionService(context, generator)
    first = asyncio.run(service.run(1))
    first_summary = first.scenes[0].summary

    revised_calls = generator.calls.count("RevisedScene")
    draft_path = context.paths.artifact("drafts", "film-01.json")
    write_model(draft_path, initial)
    refresh_stamp(draft_path)
    recovered = asyncio.run(service.run(1))
    assert generator.calls.count("RevisedScene") == revised_calls
    assert recovered.scenes[0].summary == first_summary

    asyncio.run(ReviewService(context, generator).run(1, force=True))
    asyncio.run(service.run(1))
    records = service.records(1, "F01-S001")
    scene_prompts = [
        prompt
        for output_type, prompt in zip(generator.calls, generator.prompts, strict=True)
        if output_type == "RevisedScene" and "F01-S001" in prompt
    ]

    assert len(records) == 2
    assert records[1].parent_revision_id == records[0].revision_id
    assert first_summary in scene_prompts[-1]
    assert "version-0" in service.diff(1, "F01-S001", 0, 1)

    rollback = service.rollback(1, "F01-S001", 0, "恢复初稿验证")
    current, _, _ = load_current_draft(context, 1)
    assert rollback.version == 3
    assert rollback.action == "rollback"
    assert current.scenes[0].summary == initial.scenes[0].summary


def _prepared_project(tmp_path):
    root = tmp_path / "版本链项目"
    source = tmp_path / "原著.txt"
    source.write_text(
        "第一章 出发\n林舟离开故乡。\n\n第二章 归来\n林舟带着真相回来。",
        encoding="utf-8",
    )
    context = initialize_project(root, "版本链")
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
    return context, generator
