"""问题账本的草稿纪元与检查范围新鲜度回归测试。"""

from datetime import UTC, datetime

import pytest

from novel2script.application.issues import IssueLedgerService
from novel2script.domain.screenplay import ReviewIssue
from novel2script.errors import Novel2ScriptError
from novel2script.infrastructure.json_store import write_model
from novel2script.infrastructure.project import initialize_project


def test_new_draft_starts_new_epoch_and_isolates_old_issues(tmp_path) -> None:
    context = initialize_project(tmp_path / "项目", "纪元隔离")
    service = IssueLedgerService(context, 1)
    first, ledger = service.reconcile_scope(
        "review",
        [_issue("旧草稿问题")],
        datetime.now(UTC),
        "a" * 64,
    )

    second, ledger = service.reconcile_scope(
        "quality:dialogue",
        [_issue("新草稿问题", category="dialogue")],
        datetime.now(UTC),
        "b" * 64,
    )

    assert ledger.current_epoch == 2
    assert [item.last_seen_epoch for item in ledger.entries] == [1, 2]
    assert first[0].issue_id != second[0].issue_id
    assert [item.description for item in service.current_issues(ledger)] == ["新草稿问题"]
    assert service.completed_scopes(ledger) == ["quality:dialogue"]
    assert service.stale_scopes(
        "b" * 64,
        {"review", "quality:dialogue"},
        ledger,
    ) == ["review"]
    with pytest.raises(Novel2ScriptError, match="当前问题纪元未找到"):
        service.set_status(first[0].issue_id, "accepted")


def test_old_schema_error_points_to_executable_rebuild_command(tmp_path) -> None:
    context = initialize_project(tmp_path / "项目", "旧账本提示")
    service = IssueLedgerService(context, 1)
    _, ledger = service.reconcile_scope(
        "review",
        [_issue("待迁移问题")],
        datetime.now(UTC),
        "a" * 64,
    )
    ledger.schema_version = 1
    write_model(service.path, ledger)

    with pytest.raises(
        Novel2ScriptError,
        match=r'n2s issue-rebuild --film 1 --apply --reason "重建原因"',
    ):
        service.reconcile_scope(
            "review",
            [],
            datetime.now(UTC),
            "a" * 64,
        )


def test_exact_issue_can_regress_in_a_new_draft_epoch(tmp_path) -> None:
    context = initialize_project(tmp_path / "项目", "跨纪元回归")
    service = IssueLedgerService(context, 1)
    first, _ = service.reconcile_scope(
        "review",
        [_issue("仍未解决的同一问题")],
        datetime.now(UTC),
        "a" * 64,
    )
    service.mark_resolved([first[0].issue_id], "F01-S001-R001")

    repeated, ledger = service.reconcile_scope(
        "review",
        [_issue("仍未解决的同一问题")],
        datetime.now(UTC),
        "b" * 64,
    )

    assert ledger.current_epoch == 2
    assert repeated[0].issue_id == first[0].issue_id
    assert repeated[0].status == "regressed"
    assert ledger.entries[0].first_seen_epoch == 1
    assert ledger.entries[0].last_seen_epoch == 2


def _issue(description: str, *, category: str = "continuity") -> ReviewIssue:
    return ReviewIssue.model_validate(
        {
            "severity": "error",
            "category": category,
            "scene_id": "F01-S001",
            "description": description,
            "suggested_fix": "修复。",
        }
    )
