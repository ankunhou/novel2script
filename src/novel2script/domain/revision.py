"""场景版本链、审查问题账本和锁稿记录。"""

from datetime import datetime
from typing import Literal

from pydantic import Field, model_validator

from novel2script.domain.base import DomainModel
from novel2script.domain.screenplay import FilmDraft, ReviewIssue, SceneDraft


class SceneRevisionRecord(DomainModel):
    """场景的一次不可变修订或回滚记录。"""

    revision_id: str
    film_number: int = Field(ge=1)
    scene_id: str
    version: int = Field(ge=1)
    created_at: datetime
    action: Literal["revise", "rollback", "migration", "manual"] = "revise"
    input_fingerprint: str = ""
    input_context_fingerprint: str = ""
    input_scene_fingerprint: str = ""
    input_issue_ids: list[str] = Field(default_factory=list)
    parent_revision_id: str = ""
    restored_from_revision_id: str = ""
    resolved_issue_ids: list[str] = Field(default_factory=list)
    change_summary: str = ""
    unified_diff: str = ""
    scene: SceneDraft


class SceneRevisionHistory(DomainModel):
    """单场的版本索引，最新版本始终显式记录。"""

    film_number: int = Field(ge=1)
    scene_id: str
    initial_fingerprint: str = ""
    latest_revision_id: str = ""
    revisions: list[str] = Field(default_factory=list)


class RevisionBatchEntry(DomainModel):
    """整批提交中一场已经落入版本链的修订。"""

    scene_id: str
    revision_id: str
    scene_fingerprint: str = Field(min_length=64, max_length=64)
    target_issue_ids: list[str] = Field(default_factory=list)
    resolved_issue_ids: list[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def validate_resolution_subset(self) -> "RevisionBatchEntry":
        if not set(self.resolved_issue_ids).issubset(self.target_issue_ids):
            raise ValueError("批次关闭声明必须是本次目标问题的子集。")
        return self


class RevisionBatchCommit(DomainModel):
    """聚合草稿和问题账本之间可恢复的提交日志。"""

    schema_version: int = Field(default=2, ge=1)
    batch_id: str
    film_number: int = Field(ge=1)
    status: Literal["prepared", "committed", "superseding", "superseded"] = "prepared"
    prepared_at: datetime
    committed_at: datetime | None = None
    superseded_at: datetime | None = None
    supersede_reason: str = ""
    supersede_mode: Literal["", "base_review", "result_review"] = ""
    supersession_completed_at: datetime | None = None
    base_draft_fingerprint: str = Field(min_length=64, max_length=64)
    result_draft_fingerprint: str = Field(min_length=64, max_length=64)
    report_fingerprint: str = Field(min_length=64, max_length=64)
    ledger_epoch: int = Field(ge=1)
    ledger_draft_fingerprint: str = Field(min_length=64, max_length=64)
    ledger_fingerprint: str = Field(min_length=64, max_length=64)
    entries: list[RevisionBatchEntry] = Field(min_length=1)
    draft: FilmDraft


class SceneEditPackage(DomainModel):
    """供人工编辑的单场数据及并发保护基线。"""

    film_number: int = Field(ge=1)
    scene_id: str
    exported_at: datetime
    base_revision_id: str
    base_scene_fingerprint: str = Field(min_length=64, max_length=64)
    scene: SceneDraft


class SceneEditImportResult(DomainModel):
    """人工精修入链并重新审查后的摘要。"""

    film_number: int = Field(ge=1)
    scene_id: str
    revision_id: str
    review_round: int = Field(ge=1)
    issue_count: int = Field(ge=0)
    regressed_issue_ids: list[str] = Field(default_factory=list)


class IssueScopeState(DomainModel):
    """某一检查范围在指定草稿上的最近完成状态。"""

    scope: str = ""
    round: int = Field(default=0, ge=0)
    draft_fingerprint: str = ""
    checked_at: datetime | None = None


class IssueLedgerEntry(DomainModel):
    """跨审查轮次保留的问题生命周期。"""

    issue_key: str
    lineage_key: str
    signature: str = ""
    scope_key: str = ""
    issue: ReviewIssue
    first_seen_at: datetime
    last_seen_at: datetime
    last_review_round: int = Field(ge=1)
    first_seen_epoch: int = Field(default=0, ge=0)
    last_seen_epoch: int = Field(default=0, ge=0)
    last_scope_round: int = Field(default=0, ge=0)
    last_seen_draft_fingerprint: str = ""
    resolved_by_revision_id: str = ""
    resolution_reason: str = ""
    resolved_at: datetime | None = None


class IssueLedger(DomainModel):
    """一部电影全部问题的权威账本。"""

    schema_version: int = Field(default=2, ge=1)
    film_number: int = Field(ge=1)
    review_round: int = Field(default=0, ge=0)
    current_epoch: int = Field(default=0, ge=0)
    next_issue_number: int = Field(default=1, ge=1)
    current_draft_fingerprint: str = ""
    scope_states: dict[str, IssueScopeState] = Field(default_factory=dict)
    previous_ledger_fingerprint: str = ""
    rebuilt_at: datetime | None = None
    rebuild_reason: str = ""
    entries: list[IssueLedgerEntry] = Field(default_factory=list)


class IssueLedgerRebuildPlan(DomainModel):
    """旧账本显式重建前的 dry-run 与应用审计。"""

    film_number: int = Field(ge=1)
    current_draft_fingerprint: str = ""
    previous_ledger_fingerprint: str = ""
    previous_entry_count: int = Field(default=0, ge=0)
    adopted_scopes: list[str] = Field(default_factory=list)
    adopted_issue_count: int = Field(default=0, ge=0)
    archive_path: str = ""
    warnings: list[str] = Field(default_factory=list)
    applied: bool = False


class ScriptLock(DomainModel):
    """剧本锁定时的不可变指纹。"""

    film_number: int = Field(ge=1)
    locked_at: datetime
    draft_fingerprint: str
    acceptance_fingerprint: str = ""
    quality_waived: bool = False
    waiver_reason: str = ""
    active: bool = True
    unlocked_at: datetime | None = None
    note: str = ""


class ScriptLockHistory(DomainModel):
    """锁稿与解锁操作的审计记录。"""

    film_number: int = Field(ge=1)
    records: list[ScriptLock] = Field(default_factory=list)


class LockAcceptance(DomainModel):
    """锁稿前针对当前剧本、审查和篇幅生成的验收证据。"""

    film_number: int = Field(ge=1)
    evaluated_at: datetime
    draft_fingerprint: str = Field(min_length=64, max_length=64)
    review_fingerprint: str = Field(min_length=64, max_length=64)
    issue_ledger_fingerprint: str = Field(min_length=64, max_length=64)
    ledger_epoch: int = Field(default=0, ge=0)
    stale_scopes: list[str] = Field(default_factory=list)
    integrity_blockers: list[str] = Field(default_factory=list)
    length_report_fingerprint: str = Field(min_length=64, max_length=64)
    runtime_ratio: float = Field(ge=0)
    min_runtime_ratio: float = Field(gt=0)
    max_runtime_ratio: float = Field(gt=0)
    blocking_issue_ids: list[str] = Field(default_factory=list)
    blockers: list[str] = Field(default_factory=list)
    passed: bool
