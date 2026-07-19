"""电影改编候选方案、Treatment 和分场大纲。"""

from datetime import datetime
from typing import Literal

from pydantic import Field

from novel2script.domain.base import DomainModel
from novel2script.domain.story import SourceReference


class FilmPitch(DomainModel):
    """候选方案中一部电影的简要定位。"""

    film_number: int = Field(ge=1, le=9)
    working_title: str
    logline: str
    central_question: str
    protagonist_stage_arc: str
    opening: str
    climax: str
    ending: str
    series_hook: str = ""
    source_scope: list[str] = Field(default_factory=list)


class AdaptationCandidate(DomainModel):
    """一种把原著拆成若干部电影的候选策略。"""

    candidate_id: str = Field(pattern=r"^candidate-\d{2}$")
    name: str
    film_count: int = Field(ge=1, le=9)
    theme: str
    strategy: str
    compression_notes: list[str] = Field(default_factory=list)
    merged_or_removed: list[str] = Field(default_factory=list)
    strengths: list[str] = Field(default_factory=list)
    risks: list[str] = Field(default_factory=list)
    score: int = Field(ge=0, le=100)
    films: list[FilmPitch] = Field(min_length=1)


class AdaptationPlan(DomainModel):
    """针对同一原著生成的全部改编候选方案。"""

    project_title: str
    requested_films: int | Literal["auto"] = "auto"
    target_runtime_minutes: int = Field(ge=60, le=240)
    generated_at: datetime
    recommended_candidate_id: str
    recommendation_reason: str
    candidates: list[AdaptationCandidate] = Field(min_length=1)


class AdaptationCandidateList(DomainModel):
    """模型生成部分，由应用层补充项目名和生成时间。"""

    recommended_candidate_id: str
    recommendation_reason: str
    candidates: list[AdaptationCandidate] = Field(min_length=1)


class ApprovedPlan(DomainModel):
    """用户明确批准、后续不得静默切换的方案。"""

    approved_at: datetime
    candidate: AdaptationCandidate
    target_runtime_minutes: int


class CharacterArc(DomainModel):
    """人物在单部电影内的阶段性变化。"""

    character: str
    start_state: str
    desire: str
    obstacle: str
    end_state: str


class SequencePlan(DomainModel):
    """电影中的叙事段落，默认每部八段但允许模型合理调整。"""

    sequence_number: int = Field(ge=1, le=20)
    act: Literal[1, 2, 3, 4, 5]
    title: str
    target_minutes: int = Field(ge=1, le=40)
    objective: str
    conflict: str
    turn: str
    source_refs: list[SourceReference] = Field(default_factory=list)


class FilmTreatment(DomainModel):
    """一部电影的散文式完整故事梗概。"""

    film_number: int = Field(ge=1)
    title: str
    logline: str
    theme: str
    genre: str
    tone: str
    target_runtime_minutes: int = Field(ge=60, le=240)
    protagonist_goal: str
    central_conflict: str
    opening_image: str
    inciting_incident: str
    midpoint: str
    climax: str
    ending_image: str
    synopsis: str
    character_arcs: list[CharacterArc] = Field(default_factory=list)
    sequences: list[SequencePlan] = Field(min_length=3)


class SceneCard(DomainModel):
    """正式写剧本前的单场蓝图。"""

    scene_id: str = Field(pattern=r"^F\d{2}-S\d{3}$")
    sequence_number: int = Field(ge=1)
    ordinal: int = Field(ge=1)
    heading: str
    target_minutes: float = Field(gt=0, le=15)
    characters: list[str] = Field(default_factory=list)
    objective: str
    conflict: str
    revelation: str = ""
    turn: str
    entry_state: str
    exit_state: str
    source_refs: list[SourceReference] = Field(default_factory=list)


class SceneCardList(DomainModel):
    """模型一次返回的全部场景卡。"""

    scenes: list[SceneCard] = Field(min_length=1)


class SceneCardReplanResult(DomainModel):
    """模型生成的场景卡重规划提案。"""

    rationale: str
    scenes: list[SceneCard] = Field(min_length=1)


class SceneCardReplanProposal(DomainModel):
    """等待人工应用的可追溯场景卡提案。"""

    film_number: int = Field(ge=1)
    created_at: datetime
    input_fingerprint: str = Field(min_length=64, max_length=64)
    rationale: str
    previous_scene_count: int = Field(ge=1)
    target_minutes: float = Field(gt=0)
    proposed_minutes: float = Field(gt=0)
    scenes: list[SceneCard] = Field(min_length=1)


class SceneCardReplanApplication(DomainModel):
    """人工应用场景卡提案的审计记录。"""

    film_number: int = Field(ge=1)
    applied_at: datetime
    proposal_fingerprint: str = Field(min_length=64, max_length=64)
    note: str = ""


class FilmOutline(DomainModel):
    """一部电影的 Treatment 与全部场景卡。"""

    treatment: FilmTreatment
    scenes: list[SceneCard] = Field(min_length=1)


class CharacterContinuityState(DomainModel):
    """人物在一部电影开头与结尾的连续性状态。"""

    character: str
    start_state: str
    end_state: str
    knowledge_at_end: list[str] = Field(default_factory=list)
    relationships_at_end: list[str] = Field(default_factory=list)
    physical_condition_at_end: str = ""
    key_possessions_at_end: list[str] = Field(default_factory=list)


class FilmContinuityState(DomainModel):
    """一部电影向下一部交接的权威状态。"""

    film_number: int = Field(ge=1)
    opening_state: str
    ending_state: str
    characters: list[CharacterContinuityState] = Field(default_factory=list)
    resolved_threads: list[str] = Field(default_factory=list)
    unresolved_threads: list[str] = Field(default_factory=list)
    handoff_to_next: str = ""


class SeriesContinuityBible(DomainModel):
    """多部连续电影共享的状态账本。"""

    series_title: str
    global_arc: str
    immutable_series_facts: list[str] = Field(default_factory=list)
    films: list[FilmContinuityState] = Field(min_length=1)
