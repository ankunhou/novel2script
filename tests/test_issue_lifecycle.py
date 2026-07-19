"""问题纪元、精确身份、范围收口和报告同步。"""

from datetime import UTC, datetime

import pytest

from novel2script.application.issues import IssueLedgerService
from novel2script.domain.screenplay import ReviewIssue, ReviewReport
from novel2script.errors import Novel2ScriptError
from novel2script.infrastructure.cache import cache_is_current, write_stamp
from novel2script.infrastructure.json_store import read_model, write_model
from novel2script.infrastructure.project import initialize_project

_DRAFT_A = "a" * 64
_DRAFT_B = "b" * 64


def _issue(
    description: str = "人物已受伤却正常奔跑。",
    *,
    origin: str = "full_review",
    category: str = "continuity",
) -> ReviewIssue:
    return ReviewIssue(
        origin=origin,
        severity="error",
        category=category,
        scene_id="F01-S003",
        description=description,
        suggested_fix="延续伤势或交代恢复过程。",
    )


def test_exact_resolved_issue_reappears_as_regressed(tmp_path) -> None:
    context = initialize_project(tmp_path / "项目", "问题账本")
    service = IssueLedgerService(context, 1)
    first, _ = service.reconcile_scope("review", [_issue()], datetime.now(UTC), _DRAFT_A)
    issue_id = first[0].issue_id

    service.mark_resolved([issue_id], "F01-S003-R001")
    repeated, ledger = service.reconcile_scope("review", [_issue()], datetime.now(UTC), _DRAFT_A)

    assert repeated[0].issue_id == issue_id
    assert repeated[0].status == "regressed"
    assert repeated[0].occurrences == 2
    assert ledger.entries[0].resolved_by_revision_id == ""


def test_different_description_never_inherits_identity(tmp_path) -> None:
    context = initialize_project(tmp_path / "项目", "精确身份")
    service = IssueLedgerService(context, 1)
    first, _ = service.reconcile_scope("review", [_issue()], datetime.now(UTC), _DRAFT_A)
    second, ledger = service.reconcile_scope(
        "review",
        [_issue("人物不知道密令，却提前说出了密令内容。")],
        datetime.now(UTC),
        _DRAFT_A,
    )

    assert second[0].issue_id != first[0].issue_id
    assert ledger.entries[0].issue.status == "resolved"
    assert ledger.entries[0].resolution_reason == "not_reproduced"


def test_empty_quality_scope_only_closes_itself(tmp_path) -> None:
    context = initialize_project(tmp_path / "项目", "范围收口")
    service = IssueLedgerService(context, 1)
    review, _ = service.reconcile_scope("review", [_issue()], datetime.now(UTC), _DRAFT_A)
    dialogue, _ = service.reconcile_scope(
        "quality:dialogue",
        [_issue("对白语气雷同。", origin="quality_dialogue", category="dialogue")],
        datetime.now(UTC),
        _DRAFT_A,
    )

    service.reconcile_scope("quality:dialogue", [], datetime.now(UTC), _DRAFT_A)
    current = service.current_issues()

    assert [item.issue_id for item in current] == [review[0].issue_id]
    ledger = service.load()
    closed = next(item for item in ledger.entries if item.issue.issue_id == dialogue[0].issue_id)
    assert closed.issue.status == "resolved"


def test_draft_change_makes_other_scopes_stale(tmp_path) -> None:
    context = initialize_project(tmp_path / "项目", "草稿新鲜度")
    service = IssueLedgerService(context, 1)
    service.reconcile_scope("review", [_issue()], datetime.now(UTC), _DRAFT_A)
    service.reconcile_scope(
        "quality:dialogue",
        [_issue("对白语气雷同。", origin="quality_dialogue", category="dialogue")],
        datetime.now(UTC),
        _DRAFT_A,
    )
    service.reconcile_scope("review", [_issue()], datetime.now(UTC), _DRAFT_B)

    assert service.completed_scopes() == ["review"]
    assert all(item.origin != "quality_dialogue" for item in service.current_issues())


def test_mark_resolved_materializes_report_and_refreshes_stamp(tmp_path) -> None:
    context = initialize_project(tmp_path / "项目", "报告同步")
    service = IssueLedgerService(context, 1)
    issues, ledger = service.reconcile_scope("review", [_issue()], datetime.now(UTC), _DRAFT_A)
    report = ReviewReport(
        film_number=1,
        reviewed_at=datetime.now(UTC),
        ledger_epoch=ledger.current_epoch,
        draft_fingerprint=_DRAFT_A,
        completed_scopes=["review"],
        overall_assessment="测试报告",
        issues=issues,
    )
    write_model(service.report_path, report)
    report_input = "r" * 64
    write_stamp(service.report_path, report_input, "fake-model")

    service.mark_resolved([issues[0].issue_id], "F01-S003-R001")
    updated = read_model(service.report_path, ReviewReport)

    assert updated.issues == []
    assert cache_is_current(service.report_path, report_input)


def test_batch_resolution_rejects_changed_epoch_or_draft_baseline(tmp_path) -> None:
    context = initialize_project(tmp_path / "项目", "批量关闭基线")
    service = IssueLedgerService(context, 1)
    issues, ledger = service.reconcile_scope("review", [_issue()], datetime.now(UTC), _DRAFT_A)
    claim = [([issues[0].issue_id], "F01-S003-R001")]

    for epoch, draft_fingerprint in (
        (ledger.current_epoch + 1, _DRAFT_A),
        (ledger.current_epoch, _DRAFT_B),
    ):
        with pytest.raises(Novel2ScriptError, match="纪元或草稿基线已经变化"):
            service.mark_resolved_batch(
                claim,
                expected_epoch=epoch,
                expected_draft_fingerprint=draft_fingerprint,
            )

    assert service.load().entries[0].issue.status == "open"


def test_legacy_epoch_requires_explicit_rebuild(tmp_path) -> None:
    context = initialize_project(tmp_path / "项目", "旧账本")
    service = IssueLedgerService(context, 1)
    write_model(
        service.report_path,
        ReviewReport(
            film_number=1,
            reviewed_at=datetime.now(UTC),
            overall_assessment="旧报告",
            issues=[_issue(origin="review")],
        ),
    )

    with pytest.raises(Novel2ScriptError, match="issue-rebuild"):
        service.reconcile_scope("review", [_issue()], datetime.now(UTC), _DRAFT_A)
