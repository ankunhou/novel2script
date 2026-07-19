"""识别已经由权威审查取代的旧修订提交。"""

from typing import Literal

from novel2script.application.issues import IssueLedgerService
from novel2script.application.revision_review_state import review_state_is_current
from novel2script.domain.revision import RevisionBatchCommit
from novel2script.domain.screenplay import FilmDraft, ReviewReport
from novel2script.infrastructure.cache import fingerprint
from novel2script.infrastructure.json_store import read_model
from novel2script.infrastructure.project import ProjectContext

type SupersedeMode = Literal["base_review", "result_review"]


def review_supersession_mode(
    context: ProjectContext,
    batch: RevisionBatchCommit,
) -> SupersedeMode | None:
    """权威审查更新后，区分结果侧取代和基线侧废弃。"""

    draft_path = context.paths.artifact("drafts", f"film-{batch.film_number:02d}.json")
    draft = read_model(draft_path, FilmDraft)
    draft_fingerprint = fingerprint(draft)
    if draft_fingerprint not in {
        batch.base_draft_fingerprint,
        batch.result_draft_fingerprint,
    }:
        return None
    ledger_service = IssueLedgerService(context, batch.film_number)
    ledger = ledger_service.load()
    if not ledger_service.report_path.exists():
        return None
    report = read_model(ledger_service.report_path, ReviewReport)
    if not review_state_is_current(report, ledger, ledger_service, draft_fingerprint):
        return None
    if draft_fingerprint == batch.result_draft_fingerprint:
        return "result_review" if ledger.current_epoch > batch.ledger_epoch else None
    review_changed = (
        fingerprint(ledger) != batch.ledger_fingerprint
        or fingerprint(report) != batch.report_fingerprint
    )
    return "base_review" if review_changed else None
