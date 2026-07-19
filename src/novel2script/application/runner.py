"""一键执行和基于缓存/检查点的断点续跑。"""

from pathlib import Path
from typing import Literal

from novel2script.application.analyze import AnalyzeService
from novel2script.application.approval import ApprovalService
from novel2script.application.artifacts import load_current_approved
from novel2script.application.breakdown import BreakdownService
from novel2script.application.checkpoint import PipelineCheckpointStore
from novel2script.application.continuity import ContinuityService
from novel2script.application.convergence import LengthConvergenceService
from novel2script.application.draft import DraftService
from novel2script.application.export import ExportService
from novel2script.application.helpers import ProgressCallback, no_progress
from novel2script.application.ingest import IngestService
from novel2script.application.lock import ScriptLockService
from novel2script.application.metrics import MetricsService
from novel2script.application.outline import OutlineService
from novel2script.application.planning import PlanningService
from novel2script.application.review import ReviewService
from novel2script.application.voice import VoiceBibleService
from novel2script.domain.adaptation import ApprovedPlan
from novel2script.domain.runtime import PipelineCheckpoint, PipelineRunResult
from novel2script.domain.source import SourceManifest
from novel2script.errors import Novel2ScriptError
from novel2script.infrastructure.cache import fingerprint
from novel2script.infrastructure.json_store import read_model
from novel2script.infrastructure.project import ProjectContext
from novel2script.llm import StructuredGenerator


class PipelineRunner:
    """在人工批准门之间自动执行全部可恢复阶段。"""

    def __init__(
        self,
        context: ProjectContext,
        generator: StructuredGenerator,
        progress: ProgressCallback = no_progress,
    ) -> None:
        self.context = context
        self.generator = generator
        self.progress = progress
        self.completed: list[str] = []
        self.checkpoints = PipelineCheckpointStore(context)

    async def run(
        self,
        source: Path | None = None,
        films: int | str | None = None,
        runtime: int | None = None,
        auto_approve: bool | None = None,
        revision_rounds: int | None = None,
    ) -> PipelineRunResult:
        self.completed = []
        manifest_path = self.context.paths.artifact("source", "manifest.json")
        if not manifest_path.exists():
            if source is None:
                raise Novel2ScriptError("项目尚未导入原著；run 需要 --source，或先运行 ingest。")
            IngestService(self.context).run(source)
        self.completed.append("导入")
        prior = self.checkpoints.prior() if source is None else None
        if prior is not None:
            films = films if films is not None else prior.films
            runtime = runtime if runtime is not None else prior.runtime
            revision_rounds = (
                revision_rounds if revision_rounds is not None else prior.revision_rounds
            )
            auto_approve = auto_approve if auto_approve is not None else prior.auto_approve
        selected_films = films if films is not None else self.context.config.adaptation.films
        selected_runtime = runtime or self.context.config.adaptation.runtime_minutes
        selected_rounds = 1 if revision_rounds is None else revision_rounds
        selected_auto_approve = False if auto_approve is None else auto_approve
        self._validate_parameters(selected_films, selected_runtime, selected_rounds)
        await AnalyzeService(self.context, self.generator, self.progress).run()
        self.completed.append("分析")
        plan = await PlanningService(self.context, self.generator, self.progress).run(
            films=selected_films,
            runtime=selected_runtime,
        )
        self.completed.append("候选方案")
        approved: ApprovedPlan | None
        try:
            approved, _ = load_current_approved(self.context)
        except Novel2ScriptError:
            approved = None
        checkpoint_candidate_id = (
            approved.candidate.candidate_id
            if approved is not None
            else plan.recommended_candidate_id
        )
        manifest = read_model(manifest_path, SourceManifest)
        checkpoint = self.checkpoints.load_or_create(
            self._input_key(
                manifest,
                checkpoint_candidate_id,
                selected_films,
                selected_runtime,
            ),
            selected_films,
            selected_runtime,
            selected_rounds,
            selected_auto_approve,
        )
        self._record(checkpoint, "planned")
        if approved is None:
            if not selected_auto_approve:
                return self._paused(
                    checkpoint,
                    "等待批准电影改编方案。",
                    f'n2s --project "{self.context.paths.root}" approve {plan.recommended_candidate_id}',
                    "awaiting_plan_approval",
                )
            approved = PlanningService(self.context).approve(plan.recommended_candidate_id)
        self.completed.append("方案批准")
        self._record(checkpoint, "approved")
        await OutlineService(self.context, self.generator, self.progress).run()
        self.completed.append("Treatment 与场景卡")
        self._record(checkpoint, "outlined")
        gate = ApprovalService(self.context)
        for number in range(1, approved.candidate.film_count + 1):
            for stage in ("treatment", "scene_cards"):
                if selected_auto_approve:
                    gate.approve(number, stage)
                else:
                    try:
                        gate.require(number, stage)
                    except Novel2ScriptError:
                        return self._paused(
                            checkpoint,
                            f"等待批准第 {number} 部的 {stage}。",
                            f'n2s --project "{self.context.paths.root}" approve-stage '
                            f"{'scene-cards' if stage == 'scene_cards' else stage} --film {number}",
                            f"awaiting_{stage}_approval_film_{number}",
                        )
        self.completed.append("大纲批准")
        await VoiceBibleService(self.context, self.generator, self.progress).run()
        self.completed.append("人物语言档案")
        self._record(checkpoint, "voice_bible")
        if approved.candidate.film_count > 1:
            await ContinuityService(self.context, self.generator, self.progress).run()
            self.completed.append("系列连续性")
            self._record(checkpoint, "continuity")
        for number in range(1, approved.candidate.film_count + 1):
            await DraftService(self.context, self.generator, self.progress).run(number)
            await ReviewService(self.context, self.generator, self.progress).run(number)
            completed_rounds = checkpoint.revision_rounds_completed.get(str(number), 0)
            remaining_rounds = max(0, selected_rounds - completed_rounds)
            convergence = await LengthConvergenceService(
                self.context,
                self.generator,
                self.progress,
            ).run(number, remaining_rounds)
            checkpoint.revision_rounds_completed[str(number)] = completed_rounds + len(
                convergence.rounds
            )
            self._record(checkpoint, f"converged_film_{number}")
            if convergence.status != "converged":
                next_command = convergence.next_command or (
                    f'n2s --project "{self.context.paths.root}" converge '
                    f"--film {number} --max-rounds {remaining_rounds}"
                )
                rounds_message = (
                    f"{convergence.message} 流水线修订轮次已累计 "
                    f"{checkpoint.revision_rounds_completed[str(number)]}/{selected_rounds}。"
                )
                return self._paused(
                    checkpoint,
                    rounds_message,
                    next_command,
                    f"convergence_paused_film_{number}",
                )
            MetricsService(self.context).run(number)
            BreakdownService(self.context).run(number)
        self.completed.append("剧本、审查与修订")
        locks = ScriptLockService(self.context)
        for number in range(1, approved.candidate.film_count + 1):
            try:
                locks.require_current(number)
            except Novel2ScriptError:
                return self._paused(
                    checkpoint,
                    f"第 {number} 部已完成篇幅收敛，等待严格验收和人工锁稿。",
                    f'n2s --project "{self.context.paths.root}" lock --film {number}',
                    f"awaiting_lock_film_{number}",
                )
        self.completed.append("锁稿")
        for number in range(1, approved.candidate.film_count + 1):
            exporter = ExportService(self.context)
            for output_format in ("fountain", "fdx", "pdf"):
                exporter.run(number, output_format)
        self.completed.append("专业导出")
        self._record(checkpoint, "completed", status="completed")
        return PipelineRunResult(
            status="completed",
            completed_stages=self.completed,
            message="全部电影已完成锁稿和专业格式导出。",
        )

    def _input_key(
        self,
        manifest: SourceManifest,
        candidate_id: str,
        films: int | str,
        runtime: int,
    ) -> str:
        return fingerprint(
            "pipeline-run-v1",
            manifest.sha256,
            candidate_id,
            films,
            runtime,
            self.context.config,
        )

    def _paused(
        self,
        checkpoint: PipelineCheckpoint,
        message: str,
        next_command: str,
        stage: str,
    ) -> PipelineRunResult:
        self.checkpoints.record(
            checkpoint,
            stage,
            self.completed,
            status="paused",
            pause_reason=message,
            next_command=next_command,
        )
        return PipelineRunResult(
            status="paused",
            completed_stages=self.completed,
            next_command=next_command,
            message=message,
        )

    def _record(
        self,
        checkpoint: PipelineCheckpoint,
        stage: str,
        *,
        status: Literal["running", "paused", "completed"] = "running",
    ) -> None:
        self.checkpoints.record(checkpoint, stage, self.completed, status=status)

    def _validate_parameters(
        self,
        films: int | str,
        runtime: int,
        revision_rounds: int,
    ) -> None:
        maximum = self.context.config.adaptation.max_films
        if films != "auto" and (not isinstance(films, int) or isinstance(films, bool)):
            raise Novel2ScriptError("--films 必须是正整数或 auto。")
        if isinstance(films, int) and not 1 <= films <= maximum:
            raise Novel2ScriptError(f"电影数量必须在 1 到 {maximum} 之间。")
        if not 60 <= runtime <= 240:
            raise Novel2ScriptError("单部目标时长必须在 60 到 240 分钟之间。")
        if not 0 <= revision_rounds <= 5:
            raise Novel2ScriptError("篇幅收敛修订轮数必须在 0 到 5 之间。")
