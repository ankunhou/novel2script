"""按草稿纪元和检查范围维护可审计的问题账本。"""

from collections.abc import Iterable
from datetime import UTC, datetime

from novel2script.application.issue_identity import issue_signature
from novel2script.application.issue_legacy import ledger_from_legacy_report
from novel2script.application.issue_reconciliation import (
    close_missing,
    new_entry,
    refresh_entry,
)
from novel2script.application.issue_resolution import apply_resolution_claims
from novel2script.domain.revision import IssueLedger, IssueScopeState
from novel2script.domain.screenplay import IssueStatus, ReviewIssue, ReviewReport
from novel2script.errors import Novel2ScriptError
from novel2script.infrastructure.cache import refresh_stamp, stamp_path
from novel2script.infrastructure.json_store import read_model, write_model
from novel2script.infrastructure.locking import project_write_lock
from novel2script.infrastructure.project import ProjectContext

CURRENT_LEDGER_SCHEMA = 2
REVIEW_SCOPE = "review"
QUALITY_SCOPE_PREFIX = "quality:"
_VISIBLE_STATUSES = {"open", "regressed", "accepted"}


class IssueLedgerService:
    """只在同一纪元、同一检查范围内继承问题身份。"""

    def __init__(self, context: ProjectContext, film_number: int) -> None:
        self.context = context
        self.film_number = film_number
        self.path = context.paths.artifact("reviews", f"film-{film_number:02d}.issues.json")
        self.report_path = context.paths.artifact("reviews", f"film-{film_number:02d}.json")

    def load(self) -> IssueLedger:
        """读取账本；旧报告只会建立 epoch 0，必须显式重建。"""

        if self.path.exists():
            return read_model(self.path, IssueLedger)
        if self.report_path.exists():
            report = read_model(self.report_path, ReviewReport)
            return ledger_from_legacy_report(self.film_number, report)
        return IssueLedger(film_number=self.film_number)

    def reconcile_scope(
        self,
        scope: str,
        issues: list[ReviewIssue],
        reviewed_at: datetime,
        draft_fingerprint: str,
    ) -> tuple[list[ReviewIssue], IssueLedger]:
        """完整收口一个检查范围；其他范围的状态完全不变。"""

        if not scope.strip() or len(draft_fingerprint) != 64:
            raise Novel2ScriptError("问题合并缺少有效检查范围或草稿指纹。")
        with project_write_lock(self.context):
            ledger = self.load()
            self._prepare_epoch(ledger, draft_fingerprint)
            ledger.review_round += 1
            state = ledger.scope_states.get(scope) or IssueScopeState(scope=scope)
            state.round += 1
            state.draft_fingerprint = draft_fingerprint
            state.checked_at = reviewed_at
            ledger.scope_states[scope] = state

            existing = {
                entry.signature: entry for entry in ledger.entries if entry.scope_key == scope
            }
            seen: set[str] = set()
            for issue in issues:
                signature = issue_signature(issue)
                if signature in seen:
                    continue
                seen.add(signature)
                entry = existing.get(signature)
                if entry is None:
                    entry = new_entry(
                        self.film_number,
                        ledger,
                        issue,
                        signature,
                        scope,
                        state.round,
                        reviewed_at,
                    )
                    ledger.entries.append(entry)
                else:
                    refresh_entry(entry, issue, state.round, ledger, reviewed_at, draft_fingerprint)
            close_missing(ledger, scope, state.round, seen, reviewed_at)
            write_model(self.path, ledger)
            return self.scope_issues(scope, ledger), ledger

    def current_issues(self, ledger: IssueLedger | None = None) -> list[ReviewIssue]:
        """返回当前草稿上各已完成范围的有效问题。"""

        current = ledger or self.load()
        if current.current_epoch == 0 or not current.current_draft_fingerprint:
            return []
        result: list[ReviewIssue] = []
        for scope, state in current.scope_states.items():
            if state.draft_fingerprint != current.current_draft_fingerprint:
                continue
            result.extend(self.scope_issues(scope, current))
        return sorted(result, key=lambda item: item.issue_id)

    def scope_issues(
        self,
        scope: str,
        ledger: IssueLedger | None = None,
    ) -> list[ReviewIssue]:
        """返回指定范围在当前草稿上的有效问题。"""

        current = ledger or self.load()
        state = current.scope_states.get(scope)
        if not self._scope_is_current(current, state):
            return []
        assert state is not None
        return [
            entry.issue
            for entry in current.entries
            if entry.last_seen_epoch == current.current_epoch
            and entry.scope_key == scope
            and entry.last_scope_round == state.round
            and entry.last_seen_draft_fingerprint == current.current_draft_fingerprint
            and entry.issue.status in _VISIBLE_STATUSES
        ]

    def completed_scopes(self, ledger: IssueLedger | None = None) -> list[str]:
        current = ledger or self.load()
        return sorted(
            scope
            for scope, state in current.scope_states.items()
            if self._scope_is_current(current, state)
        )

    def stale_scopes(
        self,
        draft_fingerprint: str,
        required_scopes: Iterable[str],
        ledger: IssueLedger | None = None,
    ) -> list[str]:
        """列出没有在当前账本纪元、当前草稿上完整执行的检查范围。"""

        current = ledger or self.load()
        scopes = set(required_scopes)
        if current.current_epoch == 0 or current.current_draft_fingerprint != draft_fingerprint:
            return sorted(scopes)
        return sorted(
            scope
            for scope in scopes
            if not self._scope_is_current(current, current.scope_states.get(scope))
        )

    def mark_resolved(
        self,
        issue_ids: list[str],
        revision_id: str,
        reason: str = "revision_claimed",
    ) -> None:
        """关闭修订明确处理的问题，并同步当前报告。"""

        if not issue_ids:
            return
        ledger = self.load()
        self.mark_resolved_batch(
            [(issue_ids, revision_id)],
            expected_epoch=ledger.current_epoch,
            expected_draft_fingerprint=ledger.current_draft_fingerprint,
            reason=reason,
        )

    def mark_resolved_batch(
        self,
        claims: Iterable[tuple[list[str], str]],
        *,
        expected_epoch: int,
        expected_draft_fingerprint: str,
        reason: str = "revision_claimed",
    ) -> None:
        """基于明确纪元一次写回整批修订声明，并允许故障后重放。"""

        with project_write_lock(self.context):
            ledger = self.load()
            apply_resolution_claims(
                ledger,
                list(claims),
                expected_epoch=expected_epoch,
                expected_draft_fingerprint=expected_draft_fingerprint,
                resolved_at=datetime.now(UTC),
                reason=reason,
            )
            write_model(self.path, ledger)
            self._sync_report(ledger)

    def validate_resolved_batch(
        self,
        claims: Iterable[tuple[list[str], str]],
        *,
        expected_epoch: int,
        expected_draft_fingerprint: str,
    ) -> None:
        """在聚合草稿写入前预演整批关闭，且不产生任何落盘变化。"""

        with project_write_lock(self.context):
            ledger = self.load()
            apply_resolution_claims(
                ledger,
                list(claims),
                expected_epoch=expected_epoch,
                expected_draft_fingerprint=expected_draft_fingerprint,
                resolved_at=datetime.now(UTC),
                reason="revision_claimed",
            )

    def set_status(self, issue_id: str, status: IssueStatus) -> ReviewIssue:
        """人工设置当前纪元问题状态，并同步当前报告。"""

        with project_write_lock(self.context):
            ledger = self.load()
            entry = next(
                (
                    item
                    for item in ledger.entries
                    if item.last_seen_epoch == ledger.current_epoch
                    and item.last_seen_draft_fingerprint == ledger.current_draft_fingerprint
                    and item.issue.issue_id == issue_id
                ),
                None,
            )
            if entry is None:
                raise Novel2ScriptError(f"当前问题纪元未找到问题：{issue_id}")
            entry.issue.status = status
            if status == "resolved":
                entry.resolution_reason = "manual"
                entry.resolved_at = datetime.now(UTC)
            else:
                entry.resolution_reason = ""
                entry.resolved_at = None
            write_model(self.path, ledger)
            self._sync_report(ledger)
            return entry.issue

    def _prepare_epoch(self, ledger: IssueLedger, draft_fingerprint: str) -> None:
        if ledger.schema_version < CURRENT_LEDGER_SCHEMA:
            raise Novel2ScriptError(
                "问题账本版本过旧，请先运行 "
                f'n2s issue-rebuild --film {self.film_number} --apply --reason "重建原因"。'
            )
        if ledger.current_epoch == 0:
            if ledger.entries or ledger.review_round:
                raise Novel2ScriptError(
                    "检测到旧问题账本，请先运行 "
                    f'n2s issue-rebuild --film {self.film_number} --apply --reason "重建原因"。'
                )
            ledger.schema_version = CURRENT_LEDGER_SCHEMA
            ledger.current_epoch = 1
            ledger.current_draft_fingerprint = draft_fingerprint
        elif ledger.current_draft_fingerprint != draft_fingerprint:
            ledger.current_epoch += 1
            ledger.current_draft_fingerprint = draft_fingerprint

    def _sync_report(self, ledger: IssueLedger) -> None:
        if not self.report_path.exists():
            return
        report = read_model(self.report_path, ReviewReport)
        report.issues = self.current_issues(ledger)
        report.ledger_epoch = ledger.current_epoch
        report.draft_fingerprint = ledger.current_draft_fingerprint
        report.completed_scopes = self.completed_scopes(ledger)
        write_model(self.report_path, report)
        if stamp_path(self.report_path).exists():
            refresh_stamp(self.report_path)

    @staticmethod
    def _scope_is_current(ledger: IssueLedger, state: IssueScopeState | None) -> bool:
        return bool(
            ledger.current_epoch > 0
            and ledger.current_draft_fingerprint
            and state is not None
            and state.round > 0
            and state.checked_at is not None
            and state.draft_fingerprint == ledger.current_draft_fingerprint
        )
