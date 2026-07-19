"""金标准质量评测、基线比较和可选真实模型验证。"""

import asyncio
import os
from pathlib import Path

import pytest
from pydantic import BaseModel

from novel2script.application.evaluation import QualityEvaluationService
from novel2script.config import load_runtime_settings
from novel2script.domain.evaluation import (
    EvaluationVariant,
    QualityEvaluationSuite,
    SceneQualityJudgement,
)
from novel2script.infrastructure.json_store import read_model, write_model
from novel2script.infrastructure.project import initialize_project
from novel2script.llm import AgnoStructuredGenerator
from tests.fakes import FakeGenerator


def test_golden_suite_compares_variants_and_baseline(tmp_path) -> None:
    context = initialize_project(tmp_path / "评测项目", "评测项目")
    generators: list[EvaluationFakeGenerator] = []

    def factory(_variant: EvaluationVariant) -> EvaluationFakeGenerator:
        generator = EvaluationFakeGenerator()
        generators.append(generator)
        return generator

    service = QualityEvaluationService(context, factory)
    first, first_path = asyncio.run(service.run())
    second, second_path = asyncio.run(service.run(baseline_path=first_path))

    assert first_path.exists()
    assert second_path.exists()
    assert first_path != second_path
    assert len(first.results) == 2
    assert {item.creative_temperature for item in first.results} == {0.4, 0.8}
    assert all(item.model_id == "deepseek-v4-pro" for item in first.results)
    assert all(item.baseline_delta == 0 for item in second.results)
    assert all(
        generator.calls == ["SceneDraft", "SceneQualityJudgement"] for generator in generators
    )
    assert (context.paths.output / "evaluations" / "departure-choice-v1-latest.json").exists()


class EvaluationFakeGenerator(FakeGenerator):
    async def generate[OutputT: BaseModel](
        self,
        output_type: type[OutputT],
        *,
        system: str,
        prompt: str,
        creative: bool = False,
    ) -> OutputT:
        if output_type is not SceneQualityJudgement:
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
                "fidelity_score": 92,
                "continuity_score": 88,
                "dialogue_score": 82,
                "evidence": ["旧信、渡船和人物选择与输入一致。"],
                "violations": [],
            }
        )


@pytest.mark.integration
@pytest.mark.skipif(
    os.getenv("N2S_RUN_LIVE_EVAL") != "1",
    reason="设置 N2S_RUN_LIVE_EVAL=1 才运行真实 DeepSeek 质量评测",
)
def test_live_deepseek_golden_case(tmp_path) -> None:
    """显式授权后，用一个变体执行两次真实结构化调用。"""

    context = initialize_project(tmp_path / "真实评测", "真实评测")
    suite = read_model(QualityEvaluationService.default_suite_path(), QualityEvaluationSuite)
    suite.variants = suite.variants[:1]
    suite_path = tmp_path / "live-suite.json"
    write_model(suite_path, suite)
    runtime = load_runtime_settings(Path.cwd())

    def factory(variant: EvaluationVariant) -> AgnoStructuredGenerator:
        model = context.config.model.model_copy(
            update={
                "model_id": variant.model_id,
                "creative_temperature": variant.creative_temperature,
            }
        )
        return AgnoStructuredGenerator(
            model,
            context.config.processing,
            runtime,
            context.paths.artifact("metrics", "live-eval.jsonl"),
        )

    report, _ = asyncio.run(QualityEvaluationService(context, factory).run(suite_path))

    assert len(report.results) == 1
    assert report.results[0].generated_scene.blocks
    assert report.results[0].passed is True
