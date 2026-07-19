"""电影数量候选方案生成与人工批准。"""

from datetime import UTC, datetime
from pathlib import Path

from novel2script.application.artifacts import (
    current_bible_input_fingerprint,
    load_current_bible,
    load_current_plan,
    planning_dependencies,
)
from novel2script.application.fingerprints import plan_input_fingerprint
from novel2script.application.helpers import ProgressCallback, no_progress
from novel2script.domain.adaptation import (
    AdaptationCandidateList,
    AdaptationPlan,
    ApprovedPlan,
)
from novel2script.errors import ModelOutputError, Novel2ScriptError
from novel2script.infrastructure.cache import cache_is_current, fingerprint, write_stamp
from novel2script.infrastructure.json_store import read_model, write_model
from novel2script.infrastructure.project import ProjectContext, mark_stage
from novel2script.llm import StructuredGenerator
from novel2script.prompts import COMMON_SYSTEM
from novel2script.prompts.adaptation import plan_prompt


class PlanningService:
    """生成多个候选，但只有用户批准后才允许进入大纲阶段。"""

    def __init__(
        self,
        context: ProjectContext,
        generator: StructuredGenerator | None = None,
        progress: ProgressCallback = no_progress,
    ) -> None:
        self.context = context
        self.generator = generator
        self.progress = progress

    @property
    def plan_path(self) -> Path:
        return self.context.paths.artifact("plans", "candidates.json")

    @property
    def approved_path(self) -> Path:
        return self.context.paths.artifact("plans", "approved.json")

    async def run(
        self,
        films: int | str | None = None,
        runtime: int | None = None,
        force: bool = False,
    ) -> AdaptationPlan:
        """生成候选改编策略。"""

        config = self.context.config.adaptation
        selected_films = films if films is not None else config.films
        target_runtime = runtime or config.runtime_minutes
        if isinstance(selected_films, int) and not 1 <= selected_films <= config.max_films:
            raise Novel2ScriptError(f"电影数量必须在 1 到 {config.max_films} 之间。")
        bible = load_current_bible(self.context)
        plan_fingerprint = plan_input_fingerprint(
            self.context,
            bible,
            current_bible_input_fingerprint(self.context),
            selected_films,
            target_runtime,
        )
        if not force and cache_is_current(self.plan_path, plan_fingerprint):
            self.progress("复用已有候选方案")
            return read_model(self.plan_path, AdaptationPlan)
        if self.generator is None:
            raise Novel2ScriptError("生成候选方案需要可用的模型生成器。")
        self.progress("正在生成电影改编候选方案")
        generated = await self.generator.generate(
            AdaptationCandidateList,
            system=COMMON_SYSTEM,
            prompt=plan_prompt(
                bible,
                selected_films,
                config.max_films,
                target_runtime,
            ),
            creative=True,
        )
        self._validate_candidate_counts(generated, selected_films, config.max_films)
        self._normalize_candidates(generated)
        plan = AdaptationPlan(
            project_title=self.context.config.project.name,
            requested_films=selected_films,
            target_runtime_minutes=target_runtime,
            generated_at=datetime.now(UTC),
            recommended_candidate_id=generated.recommended_candidate_id,
            recommendation_reason=generated.recommendation_reason,
            candidates=generated.candidates,
        )
        write_model(self.plan_path, plan)
        write_stamp(
            self.plan_path,
            plan_fingerprint,
            self.context.config.model.model_id,
            dependencies=planning_dependencies(
                self.context,
                bible,
                selected_films,
                target_runtime,
            ),
        )
        mark_stage(
            self.context,
            "planned",
            self.plan_path,
            f"生成 {len(plan.candidates)} 个候选方案",
        )
        return plan

    def approve(self, candidate_id: str) -> ApprovedPlan:
        """保存用户明确批准的完整候选方案快照。"""

        plan, _ = load_current_plan(self.context)
        candidate = next(
            (item for item in plan.candidates if item.candidate_id == candidate_id),
            None,
        )
        if candidate is None:
            available = "、".join(item.candidate_id for item in plan.candidates)
            raise Novel2ScriptError(f"不存在 {candidate_id}；可选方案：{available}")
        approved = ApprovedPlan(
            approved_at=datetime.now(UTC),
            candidate=candidate,
            target_runtime_minutes=plan.target_runtime_minutes,
        )
        write_model(self.approved_path, approved)
        write_stamp(
            self.approved_path,
            fingerprint(plan),
            self.context.config.model.model_id,
        )
        mark_stage(
            self.context,
            "approved",
            self.approved_path,
            f"已批准 {candidate_id}，共 {candidate.film_count} 部电影",
        )
        return approved

    @staticmethod
    def _validate_candidate_counts(
        generated: AdaptationCandidateList,
        selected_films: int | str,
        max_films: int,
    ) -> None:
        """拒绝模型擅自改变已请求的电影数量。

        film_count 是模型合同的一部分，不能在应用层静默重写；
        否则人工批准看到的会是被程序篡改过的方案。
        """

        if isinstance(selected_films, int) and len(generated.candidates) != 1:
            raise ModelOutputError(
                f"固定改编为 {selected_films} 部时必须只返回一个候选方案，"
                f"实际返回 {len(generated.candidates)} 个。"
            )

        for candidate in generated.candidates:
            actual = len(candidate.films)
            if candidate.film_count != actual:
                raise ModelOutputError(
                    f"候选方案 {candidate.candidate_id} 声明 {candidate.film_count} 部，"
                    f"但实际返回 {actual} 部。"
                )
            if actual > max_films:
                raise ModelOutputError(
                    f"候选方案 {candidate.candidate_id} 返回 {actual} 部，"
                    f"超过配置上限 {max_films} 部。"
                )
            if isinstance(selected_films, int) and actual != selected_films:
                raise ModelOutputError(
                    f"已固定改编为 {selected_films} 部，但候选方案 "
                    f"{candidate.candidate_id} 返回 {actual} 部。"
                )
            numbers = [film.film_number for film in candidate.films]
            if numbers != list(range(1, actual + 1)):
                raise ModelOutputError(
                    f"候选方案 {candidate.candidate_id} 的电影编号必须从 1 连续递增。"
                )

    @staticmethod
    def _normalize_candidates(generated: AdaptationCandidateList) -> None:
        original_recommended = generated.recommended_candidate_id
        replacement: dict[str, str] = {}
        for index, candidate in enumerate(generated.candidates, start=1):
            new_id = f"candidate-{index:02d}"
            replacement[candidate.candidate_id] = new_id
            candidate.candidate_id = new_id
        generated.recommended_candidate_id = replacement.get(
            original_recommended,
            max(generated.candidates, key=lambda item: item.score).candidate_id,
        )
