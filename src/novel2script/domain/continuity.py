"""可由规则引擎核对的逐场连续性状态。"""

from typing import Literal

from pydantic import Field, ValidationInfo, field_validator

from novel2script.domain.base import DomainModel


class CharacterSceneState(DomainModel):
    """人物在某个场景边界上的事实状态。"""

    character: str
    location: str = ""
    physical_condition: str = ""
    cultivation: str = ""
    alive: bool | None = None
    knowledge: list[str] = Field(default_factory=list)
    possessions: list[str] = Field(default_factory=list)
    relationships: list[str] = Field(default_factory=list)


class SceneStateSnapshot(DomainModel):
    """场景进入或离开时的状态快照。"""

    time_label: str = ""
    location: str = ""
    characters: list[CharacterSceneState] = Field(default_factory=list)
    established_facts: list[str] = Field(default_factory=list)


class StateChange(DomainModel):
    """场景内一项可验证的状态变化。"""

    subject: str
    field: Literal[
        "location",
        "physical_condition",
        "cultivation",
        "alive",
        "knowledge",
        "possession",
        "relationship",
        "time",
        "fact",
    ]
    before: str = ""
    after: str
    evidence_block: int | None = Field(default=None, ge=0)

    @field_validator("before", "after", mode="before")
    @classmethod
    def normalize_boolean_state(cls, value: object, info: ValidationInfo) -> object:
        """只把存活状态的布尔值规范化为稳定文本。"""
        if isinstance(value, bool):
            if info.data.get("field") != "alive":
                raise ValueError("只有 alive 状态允许使用布尔值")
            return "true" if value else "false"
        return value


class SceneContinuity(DomainModel):
    """随场景正文保存的连续性合同。"""

    entry: SceneStateSnapshot = Field(default_factory=SceneStateSnapshot)
    exit: SceneStateSnapshot = Field(default_factory=SceneStateSnapshot)
    changes: list[StateChange] = Field(default_factory=list)


class ContinuityFinding(DomainModel):
    """规则引擎发现的确定性问题。"""

    code: str
    severity: Literal["warning", "error"]
    scene_id: str
    related_scene_id: str = ""
    message: str
    evidence: list[str] = Field(default_factory=list)


class ContinuityReport(DomainModel):
    """一部电影的确定性连续性检查结果。"""

    film_number: int = Field(ge=1)
    checked_scenes: int = Field(ge=0)
    findings: list[ContinuityFinding] = Field(default_factory=list)
