"""问题精确身份及新版账本的向后兼容测试。"""

from datetime import UTC, datetime

from novel2script.application.issue_identity import issue_scope_key, issue_signature
from novel2script.domain.revision import (
    IssueLedger,
    IssueLedgerEntry,
    IssueLedgerRebuildPlan,
    IssueScopeState,
    LockAcceptance,
)
from novel2script.domain.screenplay import ReviewIssue, ReviewReport


def _issue(**changes) -> ReviewIssue:
    values = {
        "origin": "deterministic",
        "check_code": "CONTINUITY_DEAD_RETURN",
        "severity": "error",
        "category": "continuity",
        "scene_id": "F01-S003",
        "description": "人物已经死亡，却再次出场。",
        "evidence": ["上一场明确死亡", "本场正常行动"],
        "suggested_fix": "删除出场，或补充复活依据。",
    }
    values.update(changes)
    return ReviewIssue.model_validate(values)


def test_signature_excludes_suggested_fix_and_transient_state() -> None:
    original = _issue(issue_id="ISS-F01-001", status="open", occurrences=1)
    changed_advice = _issue(
        issue_id="ISS-F01-999",
        status="regressed",
        occurrences=8,
        severity="warning",
        suggested_fix="改写为回忆镜头。",
    )

    assert issue_signature(original) == issue_signature(changed_advice)
    assert len(issue_signature(original)) == 64


def test_signature_tracks_issue_facts_and_normalizes_evidence_order() -> None:
    original = _issue()
    reordered = _issue(evidence=[" 本场正常行动 ", "上一场明确死亡"])
    another_problem = _issue(description="人物仍然活着，但位置发生跳变。")

    assert issue_signature(original) == issue_signature(reordered)
    assert issue_signature(original) != issue_signature(another_problem)
    assert issue_scope_key(original) == "deterministic:continuity_dead_return"


def test_old_review_json_uses_compatible_identity_defaults() -> None:
    issue = ReviewIssue.model_validate(
        {
            "severity": "warning",
            "category": "pacing",
            "scene_id": "F01-S001",
            "description": "场景推进较慢。",
            "suggested_fix": "压缩重复动作。",
        }
    )
    report = ReviewReport.model_validate(
        {
            "film_number": 1,
            "reviewed_at": datetime.now(UTC),
            "overall_assessment": "需要调整。",
            "issues": [issue],
        }
    )

    assert issue.origin == "review"
    assert issue.check_code == ""
    assert report.ledger_epoch == 0
    assert report.draft_fingerprint == ""
    assert report.completed_scopes == []


def test_old_ledger_json_loads_with_new_audit_defaults() -> None:
    now = datetime.now(UTC)
    legacy_entry = {
        "issue_key": "legacy-key",
        "lineage_key": "F01-S001:pacing",
        "issue": _issue(origin="review", check_code="").model_dump(mode="json"),
        "first_seen_at": now,
        "last_seen_at": now,
        "last_review_round": 1,
    }
    ledger = IssueLedger.model_validate(
        {"film_number": 1, "review_round": 1, "entries": [legacy_entry]}
    )

    assert ledger.schema_version == 2
    assert ledger.current_epoch == 0
    assert ledger.next_issue_number == 1
    assert ledger.current_draft_fingerprint == ""
    assert ledger.scope_states == {}
    assert ledger.previous_ledger_fingerprint == ""
    assert ledger.rebuilt_at is None
    entry = ledger.entries[0]
    assert entry.signature == ""
    assert entry.scope_key == ""
    assert entry.first_seen_epoch == 0
    assert entry.last_seen_epoch == 0
    assert entry.last_scope_round == 0
    assert entry.last_seen_draft_fingerprint == ""
    assert entry.resolution_reason == ""
    assert entry.resolved_at is None


def test_scope_and_resolution_audit_fields_round_trip() -> None:
    now = datetime.now(UTC)
    issue = _issue(status="resolved")
    signature = issue_signature(issue)
    entry = IssueLedgerEntry(
        issue_key="stable-key",
        lineage_key="legacy-lineage",
        signature=signature,
        scope_key=issue_scope_key(issue),
        issue=issue,
        first_seen_at=now,
        last_seen_at=now,
        last_review_round=3,
        first_seen_epoch=1,
        last_seen_epoch=2,
        last_scope_round=1,
        last_seen_draft_fingerprint="a" * 64,
        resolution_reason="完整检查范围内不再出现",
        resolved_at=now,
    )
    state = IssueScopeState(
        scope=entry.scope_key,
        round=1,
        draft_fingerprint="a" * 64,
        checked_at=now,
    )
    ledger = IssueLedger(
        film_number=1,
        review_round=3,
        current_epoch=2,
        current_draft_fingerprint="a" * 64,
        scope_states={state.scope: state},
        entries=[entry],
    )
    restored = IssueLedger.model_validate_json(ledger.model_dump_json())

    assert restored.scope_states[state.scope].round == 1
    assert restored.entries[0].signature == signature
    assert restored.entries[0].resolution_reason == "完整检查范围内不再出现"


def test_rebuild_plan_has_safe_dry_run_defaults() -> None:
    plan = IssueLedgerRebuildPlan(
        film_number=1,
        current_draft_fingerprint="a" * 64,
        previous_ledger_fingerprint="b" * 64,
    )

    assert plan.previous_entry_count == 0
    assert plan.adopted_scopes == []
    assert plan.adopted_issue_count == 0
    assert plan.archive_path == ""
    assert plan.warnings == []
    assert plan.applied is False


def test_old_lock_acceptance_uses_compatible_scope_defaults() -> None:
    acceptance = LockAcceptance(
        film_number=1,
        evaluated_at=datetime.now(UTC),
        draft_fingerprint="a" * 64,
        review_fingerprint="b" * 64,
        issue_ledger_fingerprint="c" * 64,
        length_report_fingerprint="d" * 64,
        runtime_ratio=1.0,
        min_runtime_ratio=0.85,
        max_runtime_ratio=1.15,
        passed=True,
    )

    assert acceptance.ledger_epoch == 0
    assert acceptance.stale_scopes == []
    assert acceptance.integrity_blockers == []
