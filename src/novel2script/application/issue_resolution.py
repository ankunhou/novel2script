"""在同一账本纪元内批量应用场景修订声明。"""

from collections.abc import Iterable
from datetime import datetime

from novel2script.domain.revision import IssueLedger
from novel2script.errors import Novel2ScriptError


def apply_resolution_claims(
    ledger: IssueLedger,
    claims: Iterable[tuple[list[str], str]],
    *,
    expected_epoch: int,
    expected_draft_fingerprint: str,
    resolved_at: datetime,
    reason: str,
) -> None:
    """校验基线后一次性关闭问题；相同声明可安全重放。"""

    if (
        ledger.current_epoch != expected_epoch
        or ledger.current_draft_fingerprint != expected_draft_fingerprint
    ):
        raise Novel2ScriptError("问题账本纪元或草稿基线已经变化，拒绝提交修订结果。")
    targets: dict[str, str] = {}
    for issue_ids, revision_id in claims:
        for issue_id in issue_ids:
            previous = targets.setdefault(issue_id, revision_id)
            if previous != revision_id:
                raise Novel2ScriptError(f"问题 {issue_id} 被多个修订版本重复声明。")
    current_entries = {
        entry.issue.issue_id: entry
        for entry in ledger.entries
        if entry.last_seen_epoch == ledger.current_epoch
        and entry.last_seen_draft_fingerprint == ledger.current_draft_fingerprint
    }
    unknown = sorted(set(targets) - set(current_entries))
    if unknown:
        raise Novel2ScriptError(f"当前问题纪元未找到修订声明：{unknown}")
    for issue_id, revision_id in targets.items():
        entry = current_entries[issue_id]
        if entry.issue.status == "resolved" and entry.resolved_by_revision_id == revision_id:
            continue
        if entry.issue.status not in {"open", "regressed"}:
            raise Novel2ScriptError(
                f"问题 {issue_id} 当前为 {entry.issue.status}，不能由修订自动关闭。"
            )
        entry.issue.status = "resolved"
        entry.resolved_by_revision_id = revision_id
        entry.resolution_reason = reason
        entry.resolved_at = resolved_at
