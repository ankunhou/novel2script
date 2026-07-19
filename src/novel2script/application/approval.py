"""Treatment 和场景卡的显式人工批准门。"""

from datetime import UTC, datetime
from pathlib import Path

from novel2script.application.artifacts import load_current_outline
from novel2script.domain.adaptation import FilmOutline
from novel2script.domain.approval import ApprovalStage, StageApproval
from novel2script.errors import Novel2ScriptError
from novel2script.infrastructure.cache import fingerprint
from novel2script.infrastructure.json_store import read_model, write_model
from novel2script.infrastructure.project import ProjectContext


class ApprovalService:
    """防止上游内容变化后静默沿用旧批准。"""

    def __init__(self, context: ProjectContext) -> None:
        self.context = context

    def approve(
        self,
        film_number: int,
        stage: ApprovalStage,
        note: str = "",
    ) -> StageApproval:
        outline, _ = load_current_outline(self.context, film_number)
        approval = StageApproval(
            film_number=film_number,
            stage=stage,
            approved_at=datetime.now(UTC),
            artifact_fingerprint=self._fingerprint(outline, stage),
            note=note,
        )
        write_model(self._path(film_number, stage), approval)
        return approval

    def require(self, film_number: int, stage: ApprovalStage) -> StageApproval:
        outline, _ = load_current_outline(self.context, film_number)
        path = self._path(film_number, stage)
        if not path.exists():
            raise Novel2ScriptError(
                f"第 {film_number} 部的 {self._label(stage)} 尚未人工批准；"
                f"请运行 n2s approve-stage {stage} --film {film_number}。"
            )
        approval = read_model(path, StageApproval)
        if approval.artifact_fingerprint != self._fingerprint(outline, stage):
            raise Novel2ScriptError(
                f"第 {film_number} 部的 {self._label(stage)} 已变化，请重新人工批准。"
            )
        return approval

    def _path(self, film_number: int, stage: ApprovalStage) -> Path:
        return self.context.paths.artifact("approvals", f"film-{film_number:02d}.{stage}.json")

    @staticmethod
    def _fingerprint(outline: FilmOutline, stage: ApprovalStage) -> str:
        value = outline.treatment if stage == "treatment" else outline.scenes
        return fingerprint("manual-approval-v1", value)

    @staticmethod
    def _label(stage: ApprovalStage) -> str:
        return "Treatment" if stage == "treatment" else "场景卡"
