"""流水线检查点的原子存储与状态迁移。"""

from datetime import UTC, datetime
from typing import Literal

from novel2script.domain.runtime import PipelineCheckpoint
from novel2script.infrastructure.json_store import read_model, write_model
from novel2script.infrastructure.locking import project_write_lock
from novel2script.infrastructure.project import ProjectContext


class PipelineCheckpointStore:
    def __init__(self, context: ProjectContext) -> None:
        self.context = context
        self.path = context.paths.artifact("runs", "pipeline.json")

    def prior(self) -> PipelineCheckpoint | None:
        return read_model(self.path, PipelineCheckpoint) if self.path.exists() else None

    def load_or_create(
        self,
        input_key: str,
        films: int | str,
        runtime: int,
        revision_rounds: int,
        auto_approve: bool,
    ) -> PipelineCheckpoint:
        checkpoint = self.prior()
        if checkpoint is None or checkpoint.input_fingerprint != input_key:
            checkpoint = PipelineCheckpoint(
                input_fingerprint=input_key,
                films=films,
                runtime=runtime,
                revision_rounds=revision_rounds,
                auto_approve=auto_approve,
            )
        else:
            checkpoint.films = films
            checkpoint.runtime = runtime
            checkpoint.revision_rounds = revision_rounds
            checkpoint.auto_approve = auto_approve
        self.save(checkpoint)
        return checkpoint

    def record(
        self,
        checkpoint: PipelineCheckpoint,
        stage: str,
        completed_stages: list[str],
        *,
        status: Literal["running", "paused", "completed"] = "running",
        pause_reason: str = "",
        next_command: str = "",
    ) -> None:
        checkpoint.stage = stage
        checkpoint.status = status
        checkpoint.pause_reason = pause_reason
        checkpoint.next_command = next_command
        checkpoint.completed_stages = list(completed_stages)
        self.save(checkpoint)

    def save(self, checkpoint: PipelineCheckpoint) -> None:
        checkpoint.updated_at = datetime.now(UTC)
        with project_write_lock(self.context):
            write_model(self.path, checkpoint)
