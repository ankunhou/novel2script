"""运行金标准场景生成、硬检查、模型评分和基线比较。"""

import json
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path

from novel2script.application.helpers import ProgressCallback, no_progress
from novel2script.application.metrics import calculate_length
from novel2script.domain.evaluation import (
    EvaluationVariant,
    GoldenSceneCase,
    QualityCaseResult,
    QualityEvaluationReport,
    QualityEvaluationSuite,
    SceneQualityJudgement,
    VariantQualitySummary,
)
from novel2script.domain.screenplay import (
    ActionBlock,
    DialogueBlock,
    FilmDraft,
    SceneDraft,
)
from novel2script.infrastructure.json_store import read_model, write_model
from novel2script.infrastructure.project import ProjectContext
from novel2script.llm import StructuredGenerator
from novel2script.prompts import COMMON_SYSTEM, PROMPT_VERSION
from novel2script.prompts.evaluation import scene_quality_judge_prompt
from novel2script.prompts.screenplay import DRAFT_PROMPT_VERSION, draft_scene_prompt

GeneratorFactory = Callable[[EvaluationVariant], StructuredGenerator]


class QualityEvaluationService:
    """对相同金标准输入横向比较模型、温度和 Prompt 标识。"""

    def __init__(
        self,
        context: ProjectContext,
        generator_factory: GeneratorFactory,
        progress: ProgressCallback = no_progress,
    ) -> None:
        self.context = context
        self.generator_factory = generator_factory
        self.progress = progress

    @staticmethod
    def default_suite_path() -> Path:
        return Path(__file__).parents[1] / "evals" / "golden" / "departure-choice.json"

    async def run(
        self,
        suite_path: Path | None = None,
        baseline_path: Path | None = None,
    ) -> tuple[QualityEvaluationReport, Path]:
        suite = read_model(suite_path or self.default_suite_path(), QualityEvaluationSuite)
        baseline = (
            read_model(baseline_path, QualityEvaluationReport)
            if baseline_path is not None
            else None
        )
        baseline_scores = {
            (item.variant_label, item.case_id): item.total_score
            for item in (baseline.results if baseline else [])
        }
        results: list[QualityCaseResult] = []
        for variant in suite.variants:
            generator = self.generator_factory(variant)
            for case in suite.cases:
                self.progress(f"评测 {variant.label} / {case.case_id}")
                result = await self._evaluate_case(generator, variant, case)
                prior = baseline_scores.get((variant.label, case.case_id))
                if prior is not None:
                    result.baseline_delta = round(result.total_score - prior, 2)
                results.append(result)
        report = QualityEvaluationReport(
            suite_id=suite.suite_id,
            generated_at=datetime.now(UTC),
            prompt_version=f"{PROMPT_VERSION}/{DRAFT_PROMPT_VERSION}",
            results=results,
            ranking=self._ranking(suite, results),
        )
        path = self._write_report(report)
        return report, path

    async def _evaluate_case(
        self,
        generator: StructuredGenerator,
        variant: EvaluationVariant,
        case: GoldenSceneCase,
    ) -> QualityCaseResult:
        scene = await generator.generate(
            SceneDraft,
            system=COMMON_SYSTEM,
            prompt=draft_scene_prompt(
                case.outline,
                case.card,
                {**case.story_context, "golden_source_excerpt": case.source_excerpt},
                case.previous_summary,
                case.next_card,
            ),
            creative=True,
        )
        self._normalize_scene(scene, case)
        judgement = await generator.generate(
            SceneQualityJudgement,
            system=COMMON_SYSTEM,
            prompt=scene_quality_judge_prompt(case, scene),
        )
        metric = calculate_length(
            FilmDraft(
                film_number=case.outline.treatment.film_number,
                title=case.outline.treatment.title,
                generated_at=datetime.now(UTC),
                scenes=[scene],
            ),
            case.outline,
        ).scenes[0]
        hard_failures, deterministic_fidelity = self._hard_checks(case, scene)
        length_ratio = metric.calculated_minutes / metric.target_minutes
        if not case.min_length_ratio <= length_ratio <= case.max_length_ratio:
            hard_failures.append(
                f"正文时长比例 {length_ratio:.1%} 超出金标准范围 "
                f"{case.min_length_ratio:.0%}～{case.max_length_ratio:.0%}"
            )
        length_score = max(0.0, 100 - abs(length_ratio - 1) * 100)
        fidelity = judgement.fidelity_score * 0.7 + deterministic_fidelity * 0.3
        if fidelity < case.min_fidelity_score:
            hard_failures.append(f"忠实度 {fidelity:.1f} 低于金标准 {case.min_fidelity_score:.1f}")
        if judgement.continuity_score < case.min_continuity_score:
            hard_failures.append(
                f"连续性 {judgement.continuity_score} 低于金标准 {case.min_continuity_score:.1f}"
            )
        if judgement.dialogue_score < case.min_dialogue_score:
            hard_failures.append(
                f"对白 {judgement.dialogue_score} 低于金标准 {case.min_dialogue_score:.1f}"
            )
        total = fidelity * 0.35 + judgement.continuity_score * 0.25
        total += judgement.dialogue_score * 0.2 + length_score * 0.2
        total = round(max(0, min(100, total)), 2)
        return QualityCaseResult(
            case_id=case.case_id,
            variant_label=variant.label,
            model_id=variant.model_id,
            creative_temperature=variant.creative_temperature,
            prompt_label=variant.prompt_label,
            prompt_version=f"{PROMPT_VERSION}/{DRAFT_PROMPT_VERSION}",
            generated_scene=scene,
            fidelity_score=round(fidelity, 2),
            continuity_score=judgement.continuity_score,
            dialogue_score=judgement.dialogue_score,
            length_score=round(length_score, 2),
            total_score=total,
            calculated_minutes=metric.calculated_minutes,
            target_minutes=metric.target_minutes,
            hard_failures=hard_failures,
            evidence=[*judgement.evidence, *judgement.violations],
            passed=not hard_failures and total >= case.min_total_score,
        )

    @staticmethod
    def _normalize_scene(scene: SceneDraft, case: GoldenSceneCase) -> None:
        scene.scene_id = case.card.scene_id
        scene.heading = case.card.heading
        scene.source_refs = scene.source_refs or case.card.source_refs
        for block in scene.blocks:
            if isinstance(block, ActionBlock) and not block.source_refs:
                block.source_refs = case.card.source_refs

    @staticmethod
    def _hard_checks(case: GoldenSceneCase, scene: SceneDraft) -> tuple[list[str], float]:
        text = _visible_text(scene)
        failures: list[str] = []
        matched = 0
        for group in case.required_fact_groups:
            if any(term in text for term in group):
                matched += 1
            else:
                failures.append(f"缺少必要事实关键词组：{' / '.join(group)}")
        for term in case.forbidden_terms:
            if term in text:
                failures.append(f"出现禁止事实：{term}")
        speakers = {block.character for block in scene.blocks if isinstance(block, DialogueBlock)}
        for character in case.expected_dialogue_characters:
            if character not in speakers:
                failures.append(f"缺少预期对白人物：{character}")
        allowed_refs = {ref.chunk_id for ref in case.card.source_refs}
        actual_refs = {ref.chunk_id for ref in scene.source_refs}
        for block in scene.blocks:
            actual_refs.update(ref.chunk_id for ref in getattr(block, "source_refs", []))
        unknown_refs = actual_refs - allowed_refs
        if unknown_refs:
            failures.append(f"出现未知原著引用：{sorted(unknown_refs)}")
        fact_score = (
            100.0
            if not case.required_fact_groups
            else matched / len(case.required_fact_groups) * 100
        )
        return failures, fact_score

    @staticmethod
    def _ranking(
        suite: QualityEvaluationSuite,
        results: list[QualityCaseResult],
    ) -> list[VariantQualitySummary]:
        summaries = []
        for variant in suite.variants:
            items = [item for item in results if item.variant_label == variant.label]
            summaries.append(
                VariantQualitySummary(
                    variant_label=variant.label,
                    average_score=round(sum(item.total_score for item in items) / len(items), 2),
                    passed_cases=sum(item.passed for item in items),
                    total_cases=len(items),
                )
            )
        return sorted(summaries, key=lambda item: item.average_score, reverse=True)

    def _write_report(self, report: QualityEvaluationReport) -> Path:
        folder = self.context.paths.output / "evaluations"
        timestamp = report.generated_at.strftime("%Y%m%dT%H%M%S%fZ")
        path = folder / f"{report.suite_id}-{timestamp}.json"
        write_model(path, report)
        write_model(folder / f"{report.suite_id}-latest.json", report)
        return path


def _visible_text(scene: SceneDraft) -> str:
    values: list[str] = []
    for block in scene.blocks:
        data = block.model_dump(exclude={"source_refs"})
        values.append(json.dumps(data, ensure_ascii=False))
    return "\n".join(values)
