"""问题范围收口时的纯内存账本变换。"""

from datetime import datetime

from novel2script.application.issue_identity import issue_key
from novel2script.domain.revision import IssueLedger, IssueLedgerEntry
from novel2script.domain.screenplay import ReviewIssue


def new_entry(
    film_number: int,
    ledger: IssueLedger,
    issue: ReviewIssue,
    signature: str,
    scope: str,
    scope_round: int,
    seen_at: datetime,
) -> IssueLedgerEntry:
    """在当前纪元分配一个全新且不可复用的问题身份。"""

    issue.issue_id = f"ISS-F{film_number:02d}-{ledger.next_issue_number:03d}"
    ledger.next_issue_number += 1
    issue.issue_key = issue_key(film_number, ledger.current_epoch, signature)
    issue.status = "open"
    return IssueLedgerEntry(
        issue_key=issue.issue_key,
        lineage_key=f"{scope}:{issue.scene_id}:{issue.category}",
        signature=signature,
        scope_key=scope,
        issue=issue,
        first_seen_at=seen_at,
        last_seen_at=seen_at,
        last_review_round=ledger.review_round,
        first_seen_epoch=ledger.current_epoch,
        last_seen_epoch=ledger.current_epoch,
        last_scope_round=scope_round,
        last_seen_draft_fingerprint=ledger.current_draft_fingerprint,
    )


def refresh_entry(
    entry: IssueLedgerEntry,
    issue: ReviewIssue,
    scope_round: int,
    ledger: IssueLedger,
    reviewed_at: datetime,
    draft_fingerprint: str,
) -> None:
    """精确签名再次出现时继承身份，并记录回归。"""

    previous = entry.issue.status
    issue.issue_id = entry.issue.issue_id
    issue.issue_key = entry.issue_key
    issue.occurrences = entry.issue.occurrences + 1
    if previous == "resolved":
        issue.status = "regressed"
    elif previous in {"accepted", "rejected"}:
        issue.status = previous
    else:
        issue.status = "open"
    entry.issue = issue
    entry.last_seen_at = reviewed_at
    entry.last_review_round = ledger.review_round
    entry.last_seen_epoch = ledger.current_epoch
    entry.last_scope_round = scope_round
    entry.last_seen_draft_fingerprint = draft_fingerprint
    entry.resolution_reason = ""
    entry.resolved_at = None
    entry.resolved_by_revision_id = ""


def close_missing(
    ledger: IssueLedger,
    scope: str,
    scope_round: int,
    seen: set[str],
    reviewed_at: datetime,
) -> None:
    """完整检查后，把同范围未复现的问题标记为已解决。"""

    for entry in ledger.entries:
        if (
            entry.last_seen_epoch == ledger.current_epoch
            and entry.scope_key == scope
            and entry.signature not in seen
            and entry.last_scope_round < scope_round
            and entry.issue.status != "rejected"
        ):
            entry.issue.status = "resolved"
            entry.resolution_reason = "not_reproduced"
            entry.resolved_at = reviewed_at
