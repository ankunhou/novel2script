"""一键运行、断点续跑和调用指标模型。"""

from datetime import UTC, datetime
from typing import Literal

from pydantic import Field

from novel2script.domain.base import DomainModel


class PipelineCheckpoint(DomainModel):
    """一次流水线运行的参数、当前位置和暂停原因。"""

    input_fingerprint: str
    films: int | str | None = None
    runtime: int | None = None
    revision_rounds: int = Field(default=1, ge=0, le=5)
    auto_approve: bool = False
    status: Literal["running", "paused", "completed"] = "running"
    stage: str = "planned"
    pause_reason: str = ""
    next_command: str = ""
    completed_stages: list[str] = Field(default_factory=list)
    revision_rounds_completed: dict[str, int] = Field(default_factory=dict)
    updated_at: datetime = Field(default_factory=lambda: datetime.now(UTC))


class PipelineRunResult(DomainModel):
    status: Literal["paused", "completed"]
    completed_stages: list[str] = Field(default_factory=list)
    next_command: str = ""
    message: str


class RuntimeMetricsSummary(DomainModel):
    calls: int = Field(ge=0)
    successful_calls: int = Field(ge=0)
    failed_calls: int = Field(ge=0)
    input_tokens: int = Field(ge=0)
    output_tokens: int = Field(ge=0)
    cache_read_tokens: int = Field(ge=0)
    cache_miss_tokens: int = Field(ge=0)
    total_tokens: int = Field(ge=0)
    total_cost: float = Field(ge=0)
    priced_calls: int = Field(ge=0)
    estimated_cost_calls: int = Field(ge=0)
    unpriced_calls: int = Field(ge=0)
    pricing_version: str
    average_duration_seconds: float = Field(ge=0)
    estimated_remaining_calls: int = Field(ge=0)
    estimated_remaining_tokens: int = Field(ge=0)
    estimated_remaining_seconds: float = Field(ge=0)
    estimated_remaining_cost: float | None = Field(default=None, ge=0)
