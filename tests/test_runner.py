"""一键执行和断点续跑端到端测试。"""

import asyncio
from copy import deepcopy

from pydantic import BaseModel

from novel2script.application.convergence import LengthConvergenceService
from novel2script.application.planning import PlanningService
from novel2script.application.runner import PipelineRunner
from novel2script.domain.adaptation import AdaptationCandidateList
from novel2script.domain.metrics import ConvergenceRound, LengthConvergenceResult
from novel2script.domain.runtime import PipelineCheckpoint
from novel2script.infrastructure.json_store import read_model, write_model
from novel2script.infrastructure.project import initialize_project
from tests.fakes import FakeGenerator


def test_run_pauses_at_manual_plan_approval(tmp_path) -> None:
    source = tmp_path / "原著.txt"
    source.write_text("第一章 出发\n林舟离开故乡。", encoding="utf-8")
    context = initialize_project(tmp_path / "人工门项目", "人工门项目")

    result = asyncio.run(PipelineRunner(context, FakeGenerator()).run(source=source, films=2))

    assert result.status == "paused"
    assert "approve candidate-01" in result.next_command
    assert not context.paths.artifact("outlines", "film-01.json").exists()
    checkpoint = read_model(
        context.paths.artifact("runs", "pipeline.json"),
        PipelineCheckpoint,
    )
    assert checkpoint.status == "paused"
    assert checkpoint.stage == "awaiting_plan_approval"
    assert checkpoint.films == 2
    assert checkpoint.revision_rounds == 1
    assert checkpoint.next_command == result.next_command


def test_run_pauses_for_structural_replan_without_duplicate_calls(tmp_path) -> None:
    source = tmp_path / "原著.txt"
    source.write_text(
        "第一章 出发\n林舟离开故乡。\n\n第二章 归来\n林舟带着真相回来。",
        encoding="utf-8",
    )
    context = initialize_project(tmp_path / "一键项目", "一键项目")
    generator = FakeGenerator()

    first = asyncio.run(
        PipelineRunner(context, generator).run(
            source=source,
            films=2,
            auto_approve=True,
            revision_rounds=1,
        )
    )
    calls_after_first = len(generator.calls)
    second = asyncio.run(
        PipelineRunner(context, generator).run(
            auto_approve=True,
            revision_rounds=1,
        )
    )

    assert first.status == "paused"
    assert second.status == "paused"
    assert "replan-apply" in first.next_command
    assert len(generator.calls) == calls_after_first
    for film_number in (1, 2):
        assert not context.paths.artifact("locks", f"film-{film_number:02d}.json").exists()
    assert context.paths.artifact("outlines", "replans", "film-01.json").exists()
    checkpoint = read_model(
        context.paths.artifact("runs", "pipeline.json"),
        PipelineCheckpoint,
    )
    assert checkpoint.stage == "convergence_paused_film_1"
    assert "1" in checkpoint.revision_rounds_completed


def test_resume_uses_only_remaining_revision_rounds(tmp_path, monkeypatch) -> None:
    source = tmp_path / "原著.txt"
    source.write_text("第一章 出发\n林舟离开故乡。", encoding="utf-8")
    context = initialize_project(tmp_path / "轮次项目", "轮次项目")
    observed: list[int] = []

    async def fake_convergence(self, film_number: int, max_rounds: int = 3):
        observed.append(max_rounds)
        rounds = (
            [
                ConvergenceRound(
                    round_number=1,
                    before_minutes=40,
                    after_minutes=50,
                    changed_scenes=1,
                )
            ]
            if max_rounds
            else []
        )
        return LengthConvergenceResult(
            status="round_limit",
            film_number=film_number,
            target_minutes=110,
            initial_minutes=40,
            final_minutes=50,
            rounds=rounds,
            message="尚未收敛。",
        )

    monkeypatch.setattr(LengthConvergenceService, "run", fake_convergence)
    runner = PipelineRunner(context, FakeGenerator())
    first = asyncio.run(runner.run(source=source, films=2, auto_approve=True, revision_rounds=1))
    second = asyncio.run(runner.run())

    assert first.status == "paused"
    assert second.status == "paused"
    assert observed == [1, 0]
    checkpoint = read_model(
        context.paths.artifact("runs", "pipeline.json"),
        PipelineCheckpoint,
    )
    assert checkpoint.revision_rounds_completed == {"1": 1}


def test_non_recommended_approval_keeps_the_same_checkpoint_on_resume(tmp_path) -> None:
    source = tmp_path / "原著.txt"
    source.write_text("第一章 出发\n林舟离开故乡。", encoding="utf-8")
    context = initialize_project(tmp_path / "非推荐方案项目", "非推荐方案项目")
    generator = AlternativePlanGenerator()
    runner = PipelineRunner(context, generator)

    first = asyncio.run(runner.run(source=source, films="auto"))
    assert first.status == "paused"
    PlanningService(context).approve("candidate-02")
    second = asyncio.run(runner.run())
    assert second.status == "paused"

    path = context.paths.artifact("runs", "pipeline.json")
    checkpoint = read_model(path, PipelineCheckpoint)
    checkpoint.revision_rounds_completed = {"1": 1}
    write_model(path, checkpoint)
    asyncio.run(runner.run())

    resumed = read_model(path, PipelineCheckpoint)
    assert resumed.revision_rounds_completed == {"1": 1}


class AlternativePlanGenerator(FakeGenerator):
    """返回两个自动拆分方案，用于测试批准非推荐项。"""

    async def generate[OutputT: BaseModel](
        self,
        output_type: type[OutputT],
        *,
        system: str,
        prompt: str,
        creative: bool = False,
    ) -> OutputT:
        if output_type is AdaptationCandidateList:
            payload = deepcopy(self._candidate_list())
            alternative = deepcopy(payload["candidates"][0])
            payload["candidates"][0]["film_count"] = 1
            payload["candidates"][0]["films"] = payload["candidates"][0]["films"][:1]
            alternative["candidate_id"] = "candidate-02"
            alternative["name"] = "上下部方案"
            alternative["score"] = 80
            payload["candidates"].append(alternative)
            return output_type.model_validate(payload)
        return await super().generate(
            output_type,
            system=system,
            prompt=prompt,
            creative=creative,
        )
