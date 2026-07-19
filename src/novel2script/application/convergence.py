"""按确定性篇幅指标循环审查修订，并在结构性不足时回退场景卡。"""

from novel2script.application.artifacts import load_current_draft
from novel2script.application.helpers import ProgressCallback, no_progress
from novel2script.application.metrics import MetricsService
from novel2script.application.replan import SceneCardReplanService
from novel2script.application.review import ReviewService
from novel2script.application.revise import RevisionService
from novel2script.domain.metrics import (
    ConvergenceRound,
    FilmLengthReport,
    LengthConvergenceResult,
)
from novel2script.infrastructure.cache import fingerprint
from novel2script.infrastructure.json_store import write_model
from novel2script.infrastructure.project import ProjectContext
from novel2script.llm import StructuredGenerator


class LengthConvergenceService:
    """让正文确定性估算时长收敛到配置范围，而非相信模型自报值。"""

    def __init__(
        self,
        context: ProjectContext,
        generator: StructuredGenerator,
        progress: ProgressCallback = no_progress,
    ) -> None:
        self.context = context
        self.generator = generator
        self.progress = progress
        self.metrics = MetricsService(context)

    async def run(self, film_number: int, max_rounds: int = 3) -> LengthConvergenceResult:
        initial = self.metrics.run(film_number)
        if self._within_target(initial):
            return self._finish("converged", initial, initial, [], "正文篇幅已在验收范围内。")
        if self._needs_replan(initial):
            return await self._replan_result(initial, initial, [])

        rounds: list[ConvergenceRound] = []
        current = initial
        for round_number in range(1, max_rounds + 1):
            self.progress(
                f"第 {film_number} 部篇幅收敛 {round_number}/{max_rounds}："
                f"{current.calculated_minutes:.1f}/{current.target_minutes:.1f} 分钟"
            )
            await ReviewService(self.context, self.generator, self.progress).run(film_number)
            before_draft, _, _ = load_current_draft(self.context, film_number)
            before_scenes = {scene.scene_id: fingerprint(scene) for scene in before_draft.scenes}
            revised = await RevisionService(
                self.context,
                self.generator,
                self.progress,
            ).run(film_number)
            changed = sum(
                before_scenes.get(scene.scene_id) != fingerprint(scene) for scene in revised.scenes
            )
            await ReviewService(self.context, self.generator, self.progress).run(film_number)
            updated = self.metrics.run(film_number)
            rounds.append(
                ConvergenceRound(
                    round_number=round_number,
                    before_minutes=current.calculated_minutes,
                    after_minutes=updated.calculated_minutes,
                    changed_scenes=changed,
                )
            )
            if self._within_target(updated):
                return self._finish(
                    "converged",
                    initial,
                    updated,
                    rounds,
                    f"正文篇幅经过 {round_number} 轮修订后达到验收范围。",
                )
            progress = abs(current.calculated_minutes - current.target_minutes) - abs(
                updated.calculated_minutes - updated.target_minutes
            )
            if (
                self._needs_replan(updated)
                or changed == 0
                or (
                    updated.calculated_minutes < updated.target_minutes
                    and progress < self.context.config.quality.min_round_progress_minutes
                )
            ):
                return await self._replan_result(initial, updated, rounds)
            current = updated

        message = f"已达到最大 {max_rounds} 轮，正文篇幅仍未进入验收范围。"
        if current.calculated_minutes < current.target_minutes:
            return await self._replan_result(initial, current, rounds, message)
        return self._finish("round_limit", initial, current, rounds, message)

    def _within_target(self, report: FilmLengthReport) -> bool:
        quality = self.context.config.quality
        ratio = report.calculated_minutes / report.target_minutes
        return quality.min_runtime_ratio <= ratio <= quality.max_runtime_ratio

    def _needs_replan(self, report: FilmLengthReport) -> bool:
        ratio = report.calculated_minutes / report.target_minutes
        return ratio < self.context.config.quality.replan_runtime_ratio

    async def _replan_result(
        self,
        initial: FilmLengthReport,
        current: FilmLengthReport,
        rounds: list[ConvergenceRound],
        reason: str = "",
    ) -> LengthConvergenceResult:
        proposal = await SceneCardReplanService(self.context, self.generator).propose(
            current.film_number,
            current,
        )
        command = (
            f'n2s --project "{self.context.paths.root}" replan-apply --film {current.film_number}'
        )
        detail = reason or "正文严重不足或定向修订未有效收敛，已生成场景卡重规划提案。"
        return self._finish(
            "replan_required",
            initial,
            current,
            rounds,
            f"{detail} 提案共 {len(proposal.scenes)} 场、{proposal.proposed_minutes:.1f} 分钟。",
            command,
        )

    def _finish(
        self,
        status: str,
        initial: FilmLengthReport,
        current: FilmLengthReport,
        rounds: list[ConvergenceRound],
        message: str,
        next_command: str = "",
    ) -> LengthConvergenceResult:
        result = LengthConvergenceResult(
            status=status,
            film_number=current.film_number,
            target_minutes=current.target_minutes,
            initial_minutes=initial.calculated_minutes,
            final_minutes=current.calculated_minutes,
            rounds=rounds,
            message=message,
            next_command=next_command,
        )
        write_model(
            self.context.paths.artifact(
                "metrics", f"film-{current.film_number:02d}.convergence.json"
            ),
            result,
        )
        return result
