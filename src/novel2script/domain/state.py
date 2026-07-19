"""本地流水线状态。"""

from datetime import datetime
from typing import Literal

from pydantic import Field

from novel2script.domain.base import DomainModel

StageName = Literal[
    "initialized",
    "ingested",
    "analyzed",
    "planned",
    "approved",
    "outlined",
    "continuity",
    "drafted",
    "reviewed",
    "exported",
]


class StageRecord(DomainModel):
    """一个阶段最近成功执行的信息。"""

    stage: StageName
    completed_at: datetime
    artifact: str = ""
    detail: str = ""


class ProjectState(DomainModel):
    """供 status 和断点续跑使用的小型状态文件。"""

    project_name: str
    created_at: datetime
    updated_at: datetime
    stages: dict[str, StageRecord] = Field(default_factory=dict)
