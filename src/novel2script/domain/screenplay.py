"""剧本正文、审查问题和修订模型。"""

from datetime import datetime
from typing import Annotated, Literal

from pydantic import Field, model_validator

from novel2script.domain.base import DomainModel
from novel2script.domain.continuity import SceneContinuity
from novel2script.domain.story import SourceReference

IssueStatus = Literal["open", "resolved", "accepted", "rejected", "regressed"]


class ActionBlock(DomainModel):
    """动作或环境描写。"""

    kind: Literal["action"] = "action"
    text: str
    source_refs: list[SourceReference] = Field(default_factory=list)


class DialogueBlock(DomainModel):
    """人物对白。"""

    kind: Literal["dialogue"] = "dialogue"
    character: str
    parenthetical: str = ""
    text: str
    delivery: Literal["on_screen", "voice_over", "off_screen"] = "on_screen"
    dual: bool = False
    source_refs: list[SourceReference] = Field(default_factory=list)


class TransitionBlock(DomainModel):
    """少量必要的转场标记。"""

    kind: Literal["transition"] = "transition"
    text: str


class NarrationBlock(DomainModel):
    """旁白或非角色主观声音。"""

    kind: Literal["narration"] = "narration"
    text: str
    speaker: str = "旁白"
    source_refs: list[SourceReference] = Field(default_factory=list)


class MontageBlock(DomainModel):
    """由若干可拍摄节拍组成的蒙太奇。"""

    kind: Literal["montage"] = "montage"
    title: str = "蒙太奇"
    beats: list[str] = Field(min_length=1)
    source_refs: list[SourceReference] = Field(default_factory=list)


class IntercutBlock(DomainModel):
    """在两个或多个地点间交叉剪辑。"""

    kind: Literal["intercut"] = "intercut"
    locations: list[str] = Field(min_length=2)
    beats: list[str] = Field(min_length=1)
    source_refs: list[SourceReference] = Field(default_factory=list)


class SuperBlock(DomainModel):
    """画面字幕、时间或地点提示。"""

    kind: Literal["super"] = "super"
    text: str


class SpecialBlock(DomainModel):
    """无法归入常规块的克制特殊格式。"""

    kind: Literal["special"] = "special"
    label: str
    text: str


ScriptBlock = Annotated[
    ActionBlock
    | DialogueBlock
    | TransitionBlock
    | NarrationBlock
    | MontageBlock
    | IntercutBlock
    | SuperBlock
    | SpecialBlock,
    Field(discriminator="kind"),
]


class SceneDraft(DomainModel):
    """可独立生成和修订的单场剧本。"""

    scene_id: str
    heading: str
    summary: str
    estimated_minutes: float = Field(gt=0, le=20)
    blocks: list[ScriptBlock] = Field(min_length=1)
    source_refs: list[SourceReference] = Field(default_factory=list)
    continuity: SceneContinuity = Field(default_factory=SceneContinuity)

    @model_validator(mode="after")
    def validate_continuity_evidence_blocks(self) -> "SceneDraft":
        """连续性变化的证据索引必须指向本场正文块。"""

        for change in self.continuity.changes:
            if change.evidence_block is not None and change.evidence_block >= len(self.blocks):
                raise ValueError(
                    f"continuity evidence_block={change.evidence_block} 超出本场 "
                    f"blocks 边界 0..{len(self.blocks) - 1}"
                )
        return self


class FilmDraft(DomainModel):
    """按场景组成的一部完整电影剧本。"""

    film_number: int = Field(ge=1)
    title: str
    generated_at: datetime
    scenes: list[SceneDraft] = Field(min_length=1)


class ReviewIssue(DomainModel):
    """定位到具体场景的可执行审查意见。"""

    issue_id: str = ""
    issue_key: str = ""
    origin: str = "review"
    check_code: str = ""
    status: IssueStatus = "open"
    occurrences: int = Field(default=1, ge=1)
    severity: Literal["info", "warning", "error"]
    category: Literal[
        "continuity",
        "source_conflict",
        "character",
        "pacing",
        "format",
        "dialogue",
        "actionability",
    ]
    scene_id: str
    description: str
    evidence: list[str] = Field(default_factory=list)
    suggested_fix: str


class ReviewReport(DomainModel):
    """一部电影的结构化质量报告。"""

    film_number: int = Field(ge=1)
    reviewed_at: datetime
    review_round: int = Field(default=1, ge=1)
    ledger_epoch: int = Field(default=0, ge=0)
    draft_fingerprint: str = ""
    completed_scopes: list[str] = Field(default_factory=list)
    previous_report_fingerprint: str = ""
    deterministic_issue_count: int = Field(default=0, ge=0)
    overall_assessment: str
    issues: list[ReviewIssue] = Field(default_factory=list)


class ReviewResult(DomainModel):
    """模型生成的审查内容，由应用层补充电影编号和时间。"""

    overall_assessment: str
    issues: list[ReviewIssue] = Field(default_factory=list)


class RevisedScene(DomainModel):
    """模型根据选定问题返回的替换场景。"""

    scene: SceneDraft
    resolved_issue_ids: list[str] = Field(default_factory=list)
    change_summary: str
