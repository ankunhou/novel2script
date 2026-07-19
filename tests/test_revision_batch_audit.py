"""整批修订最终审计的故障恢复测试。"""

import asyncio

import pytest

import novel2script.application.revision_batch as revision_batch_module
from novel2script.application.issues import IssueLedgerService
from novel2script.application.revise import RevisionService
from novel2script.application.revision_batch import RevisionBatchCoordinator
from novel2script.application.revision_store import RevisionStore
from novel2script.domain.revision import RevisionBatchCommit
from novel2script.infrastructure.json_store import read_model
from tests.test_parallel_revision import (
    SceneAwareGenerator,
    _install_issues,
    _prepared_project,
)


def test_committed_journal_recovers_missing_audit(tmp_path, monkeypatch) -> None:
    context, _ = _prepared_project(tmp_path)
    _install_issues(context, 2)
    original_write = revision_batch_module.write_model
    attempts = 0

    def fail_first_audit(path, model):
        nonlocal attempts
        if path.parent.name == "batches" and attempts == 0:
            attempts += 1
            raise OSError("模拟已提交批次审计写入中断")
        return original_write(path, model)

    monkeypatch.setattr(revision_batch_module, "write_model", fail_first_audit)
    with pytest.raises(OSError, match="审计写入中断"):
        asyncio.run(RevisionService(context, SceneAwareGenerator()).run(1))
    monkeypatch.setattr(revision_batch_module, "write_model", original_write)

    journal = context.paths.artifact("drafts", "film-01", "revisions", "pending-batch.json")
    committed = read_model(journal, RevisionBatchCommit)
    audit = context.paths.artifact(
        "drafts", "film-01", "revisions", "batches", f"{committed.batch_id}.json"
    )
    assert committed.status == "committed"
    assert not audit.exists()
    assert IssueLedgerService(context, 1).current_issues() == []

    coordinator = RevisionBatchCoordinator(context, RevisionStore(context))
    assert coordinator.recover_pending(1) is None

    recovered = read_model(audit, RevisionBatchCommit)
    assert recovered == committed
