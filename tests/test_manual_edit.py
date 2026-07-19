"""人工单场编辑包、版本链和自动回归审查测试。"""

import asyncio

import pytest

from novel2script.application.analyze import AnalyzeService
from novel2script.application.approval import ApprovalService
from novel2script.application.artifacts import load_current_draft, load_current_review
from novel2script.application.continuity import ContinuityService
from novel2script.application.draft import DraftService
from novel2script.application.ingest import IngestService
from novel2script.application.manual_edit import ManualSceneEditService
from novel2script.application.outline import OutlineService
from novel2script.application.planning import PlanningService
from novel2script.application.review import ReviewService
from novel2script.domain.revision import SceneEditPackage
from novel2script.domain.screenplay import ActionBlock
from novel2script.errors import Novel2ScriptError
from novel2script.infrastructure.json_store import read_model, write_model
from novel2script.infrastructure.project import initialize_project
from tests.fakes import FakeGenerator


def test_manual_scene_import_creates_revision_and_reruns_review(tmp_path) -> None:
    context, generator = _prepared_project(tmp_path)
    report = asyncio.run(ReviewService(context, generator).run(1))
    resolved_id = next(issue.issue_id for issue in report.issues if issue.category == "character")
    service = ManualSceneEditService(context, generator)
    package_path = service.export_scene(1, "F01-S001")
    package = read_model(package_path, SceneEditPackage)
    package.scene.summary = "林舟经过犹豫和选择，主动登上渡船。"
    package.scene.blocks.append(ActionBlock(text="林舟回望故乡，把退票撕成两半。"))
    write_model(package_path, package)

    result = asyncio.run(
        service.import_scene(
            1,
            "F01-S001",
            package_path,
            "强化离乡选择的可见代价",
            [resolved_id],
        )
    )

    current, _, _ = load_current_draft(context, 1)
    current_report, _, _ = load_current_review(context, 1)
    records = service.store.records(1, "F01-S001")
    assert result.revision_id == "F01-S001-R001"
    assert records[-1].action == "manual"
    assert records[-1].change_summary == "强化离乡选择的可见代价"
    assert "主动登上渡船" in current.scenes[0].summary
    assert result.review_round == current_report.review_round
    assert resolved_id in result.regressed_issue_ids

    with pytest.raises(Novel2ScriptError, match="编辑包基线已经过期"):
        asyncio.run(
            service.import_scene(
                1,
                "F01-S001",
                package_path,
                "重复导入旧编辑包",
            )
        )


def test_manual_import_requires_note_and_rejects_unknown_source_refs(tmp_path) -> None:
    context, generator = _prepared_project(tmp_path)
    service = ManualSceneEditService(context, generator)
    package_path = service.export_scene(1, "F01-S001")

    with pytest.raises(Novel2ScriptError, match="必须使用 --note"):
        asyncio.run(service.import_scene(1, "F01-S001", package_path, ""))

    package = read_model(package_path, SceneEditPackage)
    package.scene.source_refs = [{"chunk_id": "UNKNOWN", "description": "不存在的依据"}]
    write_model(package_path, package)
    with pytest.raises(Novel2ScriptError, match="没有依据的引用"):
        asyncio.run(service.import_scene(1, "F01-S001", package_path, "尝试加入引用"))


def _prepared_project(tmp_path):
    root = tmp_path / "人工精修项目"
    source = tmp_path / "原著.txt"
    source.write_text(
        "第一章 出发\n林舟离开故乡。\n\n第二章 归来\n林舟带着真相回来。",
        encoding="utf-8",
    )
    context = initialize_project(root, "人工精修项目")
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
