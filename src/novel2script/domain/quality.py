"""人物语言档案和专项精修报告模型。"""

from datetime import datetime
from typing import Literal

from pydantic import Field

from novel2script.domain.base import DomainModel
from novel2script.domain.screenplay import ReviewIssue


class RelationshipVoice(DomainModel):
    target: str
    difference: str


class CharacterVoiceProfile(DomainModel):
    character: str
    rhythm: str
    vocabulary: list[str] = Field(default_factory=list)
    avoids: list[str] = Field(default_factory=list)
    subtext_strategy: str
    emotional_leak: str
    relationship_variants: list[RelationshipVoice] = Field(default_factory=list)


class VoiceBibleResult(DomainModel):
    profiles: list[CharacterVoiceProfile] = Field(default_factory=list)


class VoiceBible(DomainModel):
    generated_at: datetime
    profiles: list[CharacterVoiceProfile] = Field(default_factory=list)


QualityPassMode = Literal["dialogue", "actionability", "rhythm"]


class QualityPassReport(DomainModel):
    film_number: int = Field(ge=1)
    mode: QualityPassMode
    checked_at: datetime
    ledger_epoch: int = Field(default=0, ge=0)
    draft_fingerprint: str = ""
    scope: str = ""
    assessment: str
    issues: list[ReviewIssue] = Field(default_factory=list)
