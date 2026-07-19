"""修订提交被新审查取代、问题子集和日志完整性的回归测试。"""

import asyncio
from collections import Counter
from datetime import UTC, datetime

import pytest

import novel2script.application.revision_batch as revision_batch_module
import novel2script.application.revision_store as revision_store_module
from novel2script.application.artifacts import load_current_draft
from novel2script.application.issues import REVIEW_SCOPE, IssueLedgerService
from novel2script.application.review import ReviewService
from novel2script.application.revise import RevisionService
from novel2script.application.revision_batch import RevisionBatchCoordinator
from novel2script.application.revision_batch_integrity import revision_batch_id
from novel2script.application.revision_store import RevisionStore, revision_id
from novel2script.domain.revision import RevisionBatchCommit, SceneRevisionRecord
from novel2script.domain.screenplay import ReviewIssue, ReviewReport, SceneDraft
from novel2script.errors import Novel2ScriptError
from novel2script.infrastructure.cache import fingerprint, refresh_stamp
from novel2script.infrastructure.json_store import read_model, write_model
from novel2script.infrastructure.project import initialize_project
from tests.fakes import FakeGenerator
from tests.test_parallel_revision import (
    SceneAwareGenerator,
    _install_issues,
    _prepared_project,
)


def test_fresh_review_supersedes_pending_batch_without_closing_new_epoch(
    tmp_path,
    monkeypatch,
) -> None:
    context, _ = _prepared_project(tmp_path)
    _install_issues(context, 2)
    _fail_first_batch_resolution(monkeypatch)

    with pytest.raises(OSError, match="模拟账本提交中断"):
        asyncio.run(RevisionService(context, SceneAwareGenerator()).run(1))

    journal_path = _journal_path(context)
    pending = read_model(journal_path, RevisionBatchCommit)
    assert pending.status == "prepared"
    asyncio.run(ReviewService(context, SceneAwareGenerator()).run(1, force=True))
    ledger_service = IssueLedgerService(context, 1)
    fresh_ledger = ledger_service.load()
    assert fresh_ledger.current_epoch > pending.ledger_epoch

    coordinator = RevisionBatchCoordinator(context, RevisionStore(context))
    assert coordinator.recover_pending(1) is None

    assert ledger_service.load() == fresh_ledger
    superseded = read_model(journal_path, RevisionBatchCommit)
    assert superseded.status == "superseded"
    assert superseded.supersede_reason
    audit = context.paths.artifact(
        "drafts", "film-01", "revisions", "batches", f"{pending.batch_id}.json"
    )
    assert read_model(audit, RevisionBatchCommit).status == "superseded"
    assert coordinator.recover_pending(1) is None


def test_base_review_aborts_pending_batch_and_rebases_history(tmp_path, monkeypatch) -> None:
    context, _ = _prepared_project(tmp_path)
    scene_ids = _install_issues(context, 2)
    base, _, _ = load_current_draft(context, 1)
    draft_path = context.paths.artifact("drafts", "film-01.json")
    original_write = revision_batch_module.write_model

    def fail_result_draft(path, model):
        if path == draft_path:
            raise OSError("模拟批次日志写入后草稿提交中断")
        return original_write(path, model)

    monkeypatch.setattr(revision_batch_module, "write_model", fail_result_draft)
    with pytest.raises(OSError, match="草稿提交中断"):
        asyncio.run(RevisionService(context, SceneAwareGenerator()).run(1))
    monkeypatch.setattr(revision_batch_module, "write_model", original_write)

    pending = read_model(_journal_path(context), RevisionBatchCommit)
    asyncio.run(ReviewService(context, SceneAwareGenerator()).run(1, force=True))
    fresh_ledger = IssueLedgerService(context, 1).load()
    assert fresh_ledger.current_epoch == pending.ledger_epoch
    assert fingerprint(fresh_ledger) != pending.ledger_fingerprint

    store = RevisionStore(context)
    coordinator = RevisionBatchCoordinator(context, store)
    audit = context.paths.artifact(
        "drafts", "film-01", "revisions", "batches", f"{pending.batch_id}.json"
    )
    audit_attempts = 0

    def fail_first_audit(path, model):
        nonlocal audit_attempts
        if path == audit and audit_attempts == 0:
            audit_attempts += 1
            raise OSError("模拟废弃审计写入中断")
        return original_write(path, model)

    monkeypatch.setattr(revision_batch_module, "write_model", fail_first_audit)
    with pytest.raises(OSError, match="审计写入中断"):
        coordinator.recover_pending(1)
    monkeypatch.setattr(revision_batch_module, "write_model", original_write)
    intent = read_model(_journal_path(context), RevisionBatchCommit)
    assert intent.status == "superseding"
    assert coordinator.recover_pending(1) is None
    current_base, _, _ = load_current_draft(context, 1)
    assert fingerprint(current_base) == fingerprint(base)
    assert IssueLedgerService(context, 1).load() == fresh_ledger
    for scene_id in scene_ids:
        history = store.load_history(1, scene_id)
        latest = store.read_record(history, history.latest_revision_id)
        expected = next(scene for scene in base.scenes if scene.scene_id == scene_id)
        assert latest.action == "rollback"
        assert latest.scene == expected
    superseded = read_model(audit, RevisionBatchCommit)
    assert superseded.status == "superseded"
    assert superseded.supersede_mode == "base_review"
    assert superseded.supersession_completed_at is not None

    failed_scene = scene_ids[1]
    with pytest.raises(Novel2ScriptError, match="聚合草稿和问题账本均未更新"):
        asyncio.run(RevisionService(context, SceneAwareGenerator({failed_scene})).run(1))
    retry = SceneAwareGenerator()
    asyncio.run(RevisionService(context, retry).run(1))

    assert retry.scene_calls == Counter({failed_scene: 1})
    committed = read_model(_journal_path(context), RevisionBatchCommit)
    assert committed.status == "committed"
    assert committed.batch_id != pending.batch_id


def test_recovered_record_claims_are_clipped_to_fresh_issue_subset(tmp_path) -> None:
    context, _ = _prepared_project(tmp_path)
    draft, _, _ = load_current_draft(context, 1)
    first_scene, second_scene = (scene.scene_id for scene in draft.scenes[:2])
    original = [
        _issue(first_scene, "人物选择缺少停顿。"),
        _issue(first_scene, "人物选择缺少代价。"),
        _issue(second_scene, "人物目标缺少阻力。"),
    ]
    _replace_review_scope(context, original)
    first_id, dropped_id, second_id = (issue.issue_id for issue in original)

    with pytest.raises(Novel2ScriptError, match="聚合草稿和问题账本均未更新"):
        asyncio.run(RevisionService(context, SceneAwareGenerator({second_scene})).run(1))

    subset = [
        _issue(first_scene, "人物选择缺少停顿。"),
        _issue(second_scene, "人物目标缺少阻力。"),
    ]
    _replace_review_scope(context, subset)
    retry = SceneAwareGenerator()
    asyncio.run(RevisionService(context, retry).run(1))

    assert retry.scene_calls == Counter({second_scene: 1})
    batch = read_model(_journal_path(context), RevisionBatchCommit)
    first_entry = next(entry for entry in batch.entries if entry.scene_id == first_scene)
    assert first_entry.target_issue_ids == [first_id]
    assert first_entry.resolved_issue_ids == [first_id]
    ledger = IssueLedgerService(context, 1).load()
    dropped = next(entry for entry in ledger.entries if entry.issue.issue_id == dropped_id)
    assert dropped.issue.status == "resolved"
    assert dropped.resolution_reason == "not_reproduced"
    assert dropped.resolved_by_revision_id == ""
    resolved_ids = {
        entry.issue.issue_id for entry in ledger.entries if entry.resolved_by_revision_id
    }
    assert {first_id, second_id}.issubset(resolved_ids)


@pytest.mark.parametrize(
    ("tamper", "message"),
    [
        ("draft", "完整草稿指纹"),
        ("batch_id", "批次 ID"),
        ("claim", "问题声明完整性"),
    ],
)
def test_tampered_pending_batch_is_rejected_before_ledger_change(
    tmp_path,
    monkeypatch,
    tamper,
    message,
) -> None:
    context, _ = _prepared_project(tmp_path)
    _install_issues(context, 2)
    _fail_first_batch_resolution(monkeypatch)
    with pytest.raises(OSError):
        asyncio.run(RevisionService(context, SceneAwareGenerator()).run(1))
    ledger_service = IssueLedgerService(context, 1)
    ledger_before = ledger_service.load()
    path = _journal_path(context)
    batch = read_model(path, RevisionBatchCommit)
    if tamper == "draft":
        batch.draft.scenes[0].summary = "被篡改的批次正文。"
    elif tamper == "batch_id":
        batch.batch_id = "tampered-batch"
    else:
        fake_issue = "ISS-F01-999999"
        batch.entries[0].target_issue_ids.append(fake_issue)
        batch.entries[0].resolved_issue_ids.append(fake_issue)
        batch.batch_id = revision_batch_id(batch)
    write_model(path, batch)

    with pytest.raises(Novel2ScriptError, match=message):
        RevisionBatchCoordinator(context, RevisionStore(context)).recover_pending(1)

    assert ledger_service.load() == ledger_before


def test_initial_fingerprint_recovers_when_append_stops_before_pending(
    tmp_path, monkeypatch
) -> None:
    context = initialize_project(tmp_path / "初始快照项目", "初始快照恢复")
    store = RevisionStore(context)
    scene = SceneDraft.model_validate(FakeGenerator._scene_draft())
    write_model(
        context.paths.artifact("drafts", "film-01", "scenes", f"{scene.scene_id}.json"),
        scene,
    )
    record = SceneRevisionRecord(
        revision_id=revision_id(scene.scene_id, 1),
        film_number=1,
        scene_id=scene.scene_id,
        version=1,
        created_at=datetime.now(UTC),
        input_scene_fingerprint=fingerprint(scene),
        scene=scene,
    )
    original = revision_store_module.write_model

    def fail_pending(path, model):
        if path.name == "pending.json":
            raise OSError("模拟 initial 写入后中断")
        return original(path, model)

    monkeypatch.setattr(revision_store_module, "write_model", fail_pending)
    with pytest.raises(OSError, match="initial 写入后中断"):
        store.append(store.load_history(1, scene.scene_id), record)
    monkeypatch.setattr(revision_store_module, "write_model", original)

    recovered = store.recover_history(1, scene.scene_id)

    assert recovered.revisions == []
    assert recovered.initial_fingerprint == fingerprint(scene)
    persisted = store.load_history(1, scene.scene_id)
    assert persisted.initial_fingerprint == fingerprint(scene)


def _fail_first_batch_resolution(monkeypatch) -> None:
    original = IssueLedgerService.mark_resolved_batch
    attempts = 0

    def fail_once(self, *args, **kwargs):
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            raise OSError("模拟账本提交中断")
        return original(self, *args, **kwargs)

    monkeypatch.setattr(IssueLedgerService, "mark_resolved_batch", fail_once)


def _replace_review_scope(context, issues: list[ReviewIssue]) -> None:
    draft, _, _ = load_current_draft(context, 1)
    service = IssueLedgerService(context, 1)
    reviewed_at = datetime.now(UTC)
    _, ledger = service.reconcile_scope(
        REVIEW_SCOPE,
        issues,
        reviewed_at,
        fingerprint(draft),
    )
    report = read_model(service.report_path, ReviewReport)
    report.reviewed_at = reviewed_at
    report.review_round = ledger.review_round
    report.issues = service.current_issues(ledger)
    report.ledger_epoch = ledger.current_epoch
    report.draft_fingerprint = ledger.current_draft_fingerprint
    report.completed_scopes = service.completed_scopes(ledger)
    write_model(service.report_path, report)
    refresh_stamp(service.report_path)


def _issue(scene_id: str, description: str) -> ReviewIssue:
    return ReviewIssue(
        origin="full_review",
        severity="warning",
        category="character",
        scene_id=scene_id,
        description=description,
        suggested_fix="增加可见动作。",
    )


def _journal_path(context):
    return context.paths.artifact("drafts", "film-01", "revisions", "pending-batch.json")
