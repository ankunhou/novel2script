"""使用假模型验证端到端应用流水线。"""

import asyncio

import pytest

from novel2script.application.analyze import AnalyzeService
from novel2script.application.approval import ApprovalService
from novel2script.application.artifacts import load_current_review
from novel2script.application.continuity import ContinuityService
from novel2script.application.draft import DraftService
from novel2script.application.export import ExportService
from novel2script.application.ingest import IngestService
from novel2script.application.outline import OutlineService
from novel2script.application.planning import PlanningService
from novel2script.application.review import ReviewService
from novel2script.application.revise import RevisionService
from novel2script.errors import Novel2ScriptError
from novel2script.infrastructure.project import initialize_project
from tests.fakes import FakeGenerator


def test_full_pipeline_without_network(tmp_path) -> None:
    project_root = tmp_path / "中文电影项目"
    source = tmp_path / "原著.txt"
    source.write_text(
        "第一章 出发\n林舟离开故乡。\n\n第二章 归来\n林舟带着真相回来。",
        encoding="utf-8",
    )
    context = initialize_project(project_root, "试验小说")
    generator = FakeGenerator()

    manifest = IngestService(context).run(source)
    bible = asyncio.run(AnalyzeService(context, generator).run())
    plan = asyncio.run(PlanningService(context, generator).run(films=2, runtime=110))
    approved = PlanningService(context).approve("candidate-01")
    outlines = asyncio.run(OutlineService(context, generator).run())
    for film_number in (1, 2):
        ApprovalService(context).approve(film_number, "treatment")
        ApprovalService(context).approve(film_number, "scene_cards")
    continuity = asyncio.run(ContinuityService(context, generator).run())
    draft = asyncio.run(DraftService(context, generator).run(1))
    report = asyncio.run(ReviewService(context, generator).run(1))
    revised = asyncio.run(RevisionService(context, generator).run(1))
    cached_revision = asyncio.run(DraftService(context, generator).run(1))
    exported = ExportService(context).run(1, "fountain", working=True)

    assert len(manifest.chapters) == 2
    assert bible.characters[0].character_id == "CHAR001"
    assert plan.recommended_candidate_id == "candidate-01"
    assert approved.candidate.film_count == 2
    assert outlines[0].scenes[1].scene_id == "F01-S002"
    assert outlines[1].scenes[1].scene_id == "F02-S002"
    assert continuity.films[0].handoff_to_next == "林舟带着账本回乡。"
    assert len(draft.scenes) == len(outlines[0].scenes) == 8
    assert report.issues[0].issue_id == "ISS-F01-001"
    assert "选择" in revised.scenes[0].summary or "犹豫" in revised.scenes[0].summary
    assert cached_revision.scenes[0].summary == revised.scenes[0].summary
    with pytest.raises(Novel2ScriptError, match="审查报告不存在或已过期"):
        load_current_review(context, 1)
    assert "@林舟" in exported.read_text(encoding="utf-8")
    assert ".外景·河湾镇渡口·晨" in exported.read_text(encoding="utf-8")
    assert exported.name == "film-01-working.fountain"
