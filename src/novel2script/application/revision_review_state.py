"""判断审查报告与权威问题账本是否共同绑定当前草稿。"""

from novel2script.application.issues import IssueLedgerService
from novel2script.domain.revision import IssueLedger
from novel2script.domain.screenplay import ReviewReport
from novel2script.errors import Novel2ScriptError
from novel2script.infrastructure.cache import fingerprint


def review_state_is_current(
    report: ReviewReport,
    ledger: IssueLedger,
    ledger_service: IssueLedgerService,
    draft_fingerprint: str,
) -> bool:
    current_issues = ledger_service.current_issues(ledger)
    return bool(
        ledger.current_epoch > 0
        and ledger.current_draft_fingerprint == draft_fingerprint
        and report.ledger_epoch == ledger.current_epoch
        and report.draft_fingerprint == draft_fingerprint
        and set(report.completed_scopes) == set(ledger_service.completed_scopes(ledger))
        and fingerprint(report.issues) == fingerprint(current_issues)
    )


def validate_review_state(
    report: ReviewReport,
    ledger: IssueLedger,
    ledger_service: IssueLedgerService,
    draft_fingerprint: str,
) -> None:
    """修订只消费与当前草稿完全一致的权威问题集合。"""

    if not review_state_is_current(report, ledger, ledger_service, draft_fingerprint):
        raise Novel2ScriptError("审查报告与当前问题账本不一致，请重新运行 review。")
