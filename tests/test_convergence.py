"""篇幅收敛和场景卡结构回退测试。"""

import asyncio

import pytest
from pydantic import BaseModel

from novel2script.application.analyze import AnalyzeService
from novel2script.application.approval import ApprovalService
from novel2script.application.artifacts import load_current_draft, load_current_outline
from novel2script.application.continuity import ContinuityService
from novel2script.application.convergence import LengthConvergenceService
from novel2script.application.draft import DraftService
from novel2script.application.ingest import IngestService
from novel2script.application.outline import OutlineService
from novel2script.application.planning import PlanningService
from novel2script.application.replan import SceneCardReplanService
from novel2script.domain.screenplay import ActionBlock, RevisedScene
from novel2script.errors import Novel2ScriptError
from novel2script.infrastructure.cache import refresh_stamp
from novel2script.infrastructure.json_store import write_model
from novel2script.infrastructure.project import initialize_project
from tests.fakes import FakeGenerator


def test_severe_shortage_creates_proposal_and_requires_reapproval(tmp_path) -> None:
    context, generator = _prepared_project(tmp_path)
    before, _ = load_current_outline(context, 1)

    result = asyncio.run(LengthConvergenceService(context, generator).run(1, max_rounds=2))

    assert result.status == "replan_required"
    assert "replan-apply" in result.next_command
    proposal = asyncio.run(SceneCardReplanService(context, generator).propose(1))
    assert len(proposal.scenes) == 40
    assert proposal.proposed_minutes == 110
    unchanged, _ = load_current_outline(context, 1)
    assert unchanged.scenes == before.scenes

    application = SceneCardReplanService(context, None).apply(1, "确认补足结构缺口")
    updated, _ = load_current_outline(context, 1)
    assert application.note == "确认补足结构缺口"
    assert len(updated.scenes) == 40
    with pytest.raises(Novel2ScriptError, match=r"场景卡.*已变化"):
        ApprovalService(context).require(1, "scene_cards")
    with pytest.raises(Novel2ScriptError, match="剧本不存在或已过期"):
        load_current_draft(context, 1)


def test_targeted_revision_recalculates_until_runtime_converges(tmp_path) -> None:
    context, generator = _prepared_project(tmp_path)
    asyncio.run(SceneCardReplanService(context, generator).propose(1))
    SceneCardReplanService(context, None).apply(1, "测试定向扩写")
    ApprovalService(context).approve(1, "scene_cards")
    draft = asyncio.run(DraftService(context, generator).run(1))
    for scene in draft.scenes:
        scene.blocks = [ActionBlock(text="追" * 700)]
        scene.estimated_minutes = 2.1
    draft_path = context.paths.artifact("drafts", "film-01.json")
    write_model(draft_path, draft)
    refresh_stamp(draft_path)

    expanding = ExpandingGenerator()
    result = asyncio.run(LengthConvergenceService(context, expanding).run(1, max_rounds=2))

    assert result.status == "converged"
    assert len(result.rounds) == 1
    assert result.rounds[0].changed_scenes == 40
    assert result.final_minutes >= result.target_minutes * context.config.quality.min_runtime_ratio
    assert expanding.calls.count("RevisedScene") == 40


class ExpandingGenerator(FakeGenerator):
    """把每个过短场景扩到接近 2.75 分钟的确定性假模型。"""

    async def generate[OutputT: BaseModel](
        self,
        output_type: type[OutputT],
        *,
        system: str,
        prompt: str,
        creative: bool = False,
    ) -> OutputT:
        if output_type is not RevisedScene:
            return await super().generate(
                output_type,
                system=system,
                prompt=prompt,
                creative=creative,
            )
        self.calls.append(output_type.__name__)
        self.prompts.append(prompt)
        return output_type.model_validate(
            {
                "scene": {
                    "scene_id": "F01-S001",
                    "heading": "内景·线索地点·日",
                    "summary": "林舟在阻力中付出代价，获得下一条线索。",
                    "estimated_minutes": 2.75,
                    "blocks": [{"kind": "action", "text": "追" * 900}],
                },
                "resolved_issue_ids": [],
                "change_summary": "补充行动阻力、选择与代价。",
            }
        )


def _prepared_project(tmp_path):
    root = tmp_path / "篇幅项目"
    source = tmp_path / "原著.txt"
    source.write_text(
        "第一章 出发\n林舟离开故乡。\n\n第二章 归来\n林舟带着真相回来。",
        encoding="utf-8",
    )
    context = initialize_project(root, "篇幅项目")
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
