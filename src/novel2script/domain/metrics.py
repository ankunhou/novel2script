"""剧本篇幅、确定性时长估算和预算校验模型。"""

from datetime import datetime
from typing import Literal

from pydantic import Field

from novel2script.domain.base import DomainModel


class RuntimeEstimationProfile(DomainModel):
    """中文电影剧本时长估算的可调参数，随报告一起留存。"""

    calculation_version: str = "zh-screen-time-v2-configurable"
    dialogue_chars_per_second: float = Field(default=4.2, gt=0, le=20)
    narration_chars_per_second: float = Field(default=4.0, gt=0, le=20)
    action_chars_per_second: float = Field(default=5.5, gt=0, le=20)
    montage_chars_per_second: float = Field(default=4.5, gt=0, le=20)
    dialogue_pause_seconds: float = Field(default=0.8, ge=0, le=10)
    narration_pause_seconds: float = Field(default=0.8, ge=0, le=10)
    action_beat_seconds: float = Field(default=1.8, ge=0, le=30)
    montage_beat_seconds: float = Field(default=1.5, ge=0, le=30)
    minimum_visual_seconds: float = Field(default=2.0, ge=0, le=30)
    transition_seconds: float = Field(default=1.0, ge=0, le=30)
    lines_per_page: int = Field(default=55, ge=20, le=100)


class SceneLengthMetric(DomainModel):
    """单场的确定性篇幅计算结果。"""

    scene_id: str
    sequence_number: int = Field(ge=1)
    dialogue_chars: int = Field(ge=0)
    action_chars: int = Field(ge=0)
    narration_chars: int = Field(ge=0)
    formatted_lines: int = Field(ge=1)
    script_pages: float = Field(ge=0)
    calculated_minutes: float = Field(ge=0)
    model_estimated_minutes: float = Field(gt=0)
    target_minutes: float = Field(gt=0)


class SequenceLengthMetric(DomainModel):
    """Sequence 的累计时长。"""

    sequence_number: int = Field(ge=1)
    scene_count: int = Field(ge=0)
    calculated_minutes: float = Field(ge=0)
    target_minutes: float = Field(gt=0)


class LengthFinding(DomainModel):
    """场、段落或全片的预算偏差。"""

    code: str
    scope: Literal["scene", "sequence", "film"]
    scope_id: str
    severity: Literal["warning", "error"]
    target_minutes: float = Field(gt=0)
    calculated_minutes: float = Field(ge=0)
    message: str


class FilmLengthReport(DomainModel):
    """一部电影可复算的篇幅和时长报告。"""

    film_number: int = Field(ge=1)
    title: str
    calculated_at: datetime
    calculation_version: str = "zh-screen-time-v2-configurable"
    estimation_profile: RuntimeEstimationProfile = Field(default_factory=RuntimeEstimationProfile)
    target_minutes: float = Field(gt=0)
    model_estimated_minutes: float = Field(ge=0)
    calculated_minutes: float = Field(ge=0)
    estimated_script_pages: float = Field(ge=0)
    rendered_pdf_pages: int = Field(default=0, ge=0)
    scenes: list[SceneLengthMetric] = Field(default_factory=list)
    sequences: list[SequenceLengthMetric] = Field(default_factory=list)
    findings: list[LengthFinding] = Field(default_factory=list)


class ConvergenceRound(DomainModel):
    """一次审查修订前后的确定性篇幅变化。"""

    round_number: int = Field(ge=1)
    before_minutes: float = Field(ge=0)
    after_minutes: float = Field(ge=0)
    changed_scenes: int = Field(ge=0)


class LengthConvergenceResult(DomainModel):
    """篇幅收敛的终态和下一步。"""

    status: Literal["converged", "replan_required", "round_limit", "stalled"]
    film_number: int = Field(ge=1)
    target_minutes: float = Field(gt=0)
    initial_minutes: float = Field(ge=0)
    final_minutes: float = Field(ge=0)
    rounds: list[ConvergenceRound] = Field(default_factory=list)
    message: str
    next_command: str = ""
