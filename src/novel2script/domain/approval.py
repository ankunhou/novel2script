"""需要人工确认的阶段批准记录。"""

from datetime import datetime
from typing import Literal

from pydantic import Field

from novel2script.domain.base import DomainModel

ApprovalStage = Literal["treatment", "scene_cards"]


class StageApproval(DomainModel):
    """批准记录只对当时的产物指纹有效。"""

    film_number: int = Field(ge=1)
    stage: ApprovalStage
    approved_at: datetime
    artifact_fingerprint: str
    note: str = ""
