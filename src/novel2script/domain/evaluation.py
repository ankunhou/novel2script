"""小型金标准场景、评测变体和可比较质量报告。"""

from datetime import datetime

from pydantic import Field

from novel2script.domain.adaptation import FilmOutline, SceneCard
from novel2script.domain.base import DomainModel
from novel2script.domain.screenplay import SceneDraft


class GoldenSceneCase(DomainModel):
    """一个可重复生成和评分的短场景金标准。"""

    case_id: str
    title: str
    source_excerpt: str
    outline: FilmOutline
    card: SceneCard
    story_context: dict[str, object] = Field(default_factory=dict)
    previous_summary: str = ""
    next_card: SceneCard | None = None
    required_fact_groups: list[list[str]] = Field(default_factory=list)
    forbidden_terms: list[str] = Field(default_factory=list)
    expected_dialogue_characters: list[str] = Field(default_factory=list)
    min_length_ratio: float = Field(default=0.7, ge=0.3, le=1)
    max_length_ratio: float = Field(default=1.3, ge=1, le=2)
    min_fidelity_score: float = Field(default=70, ge=0, le=100)
    min_continuity_score: float = Field(default=70, ge=0, le=100)
    min_dialogue_score: float = Field(default=60, ge=0, le=100)
    min_total_score: float = Field(default=75, ge=0, le=100)


class EvaluationVariant(DomainModel):
    """一次评测使用的模型和创作参数。"""

    label: str
    model_id: str
    creative_temperature: float = Field(ge=0, le=2)
    prompt_label: str = "current"


class QualityEvaluationSuite(DomainModel):
    """金标准案例和需要横向比较的变体。"""

    suite_id: str
    description: str
    variants: list[EvaluationVariant] = Field(min_length=1)
    cases: list[GoldenSceneCase] = Field(min_length=1)


class SceneQualityJudgement(DomainModel):
    """低温模型依据原文和批准场景卡给出的专项评分。"""

    fidelity_score: int = Field(ge=0, le=100)
    continuity_score: int = Field(ge=0, le=100)
    dialogue_score: int = Field(ge=0, le=100)
    evidence: list[str] = Field(default_factory=list)
    violations: list[str] = Field(default_factory=list)


class QualityCaseResult(DomainModel):
    """一个变体在一个案例上的可复核结果。"""

    case_id: str
    variant_label: str
    model_id: str
    creative_temperature: float
    prompt_label: str
    prompt_version: str
    generated_scene: SceneDraft
    fidelity_score: float = Field(ge=0, le=100)
    continuity_score: float = Field(ge=0, le=100)
    dialogue_score: float = Field(ge=0, le=100)
    length_score: float = Field(ge=0, le=100)
    total_score: float = Field(ge=0, le=100)
    calculated_minutes: float = Field(ge=0)
    target_minutes: float = Field(gt=0)
    hard_failures: list[str] = Field(default_factory=list)
    evidence: list[str] = Field(default_factory=list)
    passed: bool
    baseline_delta: float | None = None


class VariantQualitySummary(DomainModel):
    """同一变体跨案例的平均分和通过率。"""

    variant_label: str
    average_score: float = Field(ge=0, le=100)
    passed_cases: int = Field(ge=0)
    total_cases: int = Field(ge=1)


class QualityEvaluationReport(DomainModel):
    """可保存、比较并作为回归基线的完整评测报告。"""

    suite_id: str
    generated_at: datetime
    prompt_version: str
    results: list[QualityCaseResult] = Field(default_factory=list)
    ranking: list[VariantQualitySummary] = Field(default_factory=list)
