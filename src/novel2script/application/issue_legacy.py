"""旧审查报告到账本 epoch 0 的只读兼容转换。"""

from novel2script.application.issue_identity import issue_key, issue_signature
from novel2script.domain.revision import IssueLedger, IssueLedgerEntry
from novel2script.domain.screenplay import ReviewReport


def ledger_from_legacy_report(film_number: int, report: ReviewReport) -> IssueLedger:
    """把旧汇总报告投影为待显式重建的 epoch 0 账本。"""

    ledger = IssueLedger(film_number=film_number, review_round=report.review_round)
    for issue in report.issues:
        if not issue.issue_id:
            issue.issue_id = f"ISS-F{film_number:02d}-{len(ledger.entries) + 1:03d}"
        signature = issue_signature(issue)
        issue.issue_key = issue.issue_key or issue_key(film_number, 0, signature)
        ledger.entries.append(
            IssueLedgerEntry(
                issue_key=issue.issue_key,
                lineage_key=f"legacy:{issue.scene_id}:{issue.category}",
                signature=signature,
                issue=issue,
                first_seen_at=report.reviewed_at,
                last_seen_at=report.reviewed_at,
                last_review_round=max(1, ledger.review_round),
            )
        )
    ledger.next_issue_number = next_issue_number(ledger)
    return ledger


def next_issue_number(ledger: IssueLedger) -> int:
    """在全部历史纪元之后分配永不复用的问题流水号。"""

    maximum = 0
    for entry in ledger.entries:
        suffix = entry.issue.issue_id.rsplit("-", 1)[-1]
        if suffix.isdigit():
            maximum = max(maximum, int(suffix))
    return maximum + 1
