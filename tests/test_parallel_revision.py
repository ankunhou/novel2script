"""场景并发修订的上限、顺序和两级故障恢复。"""

import asyncio
import re
from collections import Counter
from datetime import UTC, datetime
from typing import cast

import pytest
from pydantic import BaseModel

import novel2script.application.revision_store as revision_store_module
from novel2script.application.analyze import AnalyzeService
from novel2script.application.approval import ApprovalService
from novel2script.application.artifacts import load_current_draft
from novel2script.application.continuity import ContinuityService
from novel2script.application.draft import DraftService
from novel2script.application.ingest import IngestService
from novel2script.application.issues import REVIEW_SCOPE, IssueLedgerService
from novel2script.application.outline import OutlineService
from novel2script.application.planning import PlanningService
from novel2script.application.review import ReviewService
from novel2script.application.revise import RevisionService
from novel2script.application.revision_recovery import interrupted_recovery
from novel2script.application.revision_store import RevisionStore, revision_id
from novel2script.domain.revision import (
    RevisionBatchCommit,
    SceneRevisionRecord,
)
from novel2script.domain.screenplay import (
    ReviewIssue,
    ReviewReport,
    RevisedScene,
    SceneDraft,
)
from novel2script.errors import Novel2ScriptError
from novel2script.infrastructure.cache import fingerprint, refresh_stamp
from novel2script.infrastructure.json_store import read_model, write_model
from novel2script.infrastructure.project import initialize_project
from tests.fakes import FakeGenerator


class SceneAwareGenerator(FakeGenerator):
    """按 Prompt 中的场景 ID 返回结果，并记录真实并发。"""

    def __init__(self, failures: set[str] | None = None) -> None:
        super().__init__()
        self.failures = failures or set()
        self.active = 0
        self.maximum_active = 0
        self.scene_calls: Counter[str] = Counter()

    async def generate[OutputT: BaseModel](
        self,
        output_type: type[OutputT],
        *,
        system: str,
        prompt: str,
        creative: bool = False,
    ) -> OutputT:
        if output_type is not RevisedScene:
            return await super().generate(
                output_type,
                system=system,
                prompt=prompt,
                creative=creative,
            )
        scene_id = re.search(r"F\d{2}-S\d{3}", prompt).group(0)  # type: ignore[union-attr]
        self.calls.append(output_type.__name__)
        self.prompts.append(prompt)
        self.scene_calls[scene_id] += 1
        self.active += 1
        self.maximum_active = max(self.maximum_active, self.active)
        try:
            await asyncio.sleep(0.03)
            if scene_id in self.failures:
                raise RuntimeError(f"模拟 {scene_id} 失败")
            data = self._revision()
            data["scene"]["scene_id"] = scene_id
            data["scene"]["summary"] = f"{scene_id} 已完成并发修订。"
            data["resolved_issue_ids"] = sorted(set(re.findall(r"ISS-F\d{2}-\d+", prompt)))
            return cast(OutputT, RevisedScene.model_validate(data))
        finally:
            self.active -= 1


def test_revision_is_bounded_parallel_and_preserves_scene_order(tmp_path) -> None:
    context, _ = _prepared_project(tmp_path)
    scene_ids = _install_issues(context, 4)
    generator = SceneAwareGenerator()
    before, _, _ = load_current_draft(context, 1)

    revised = asyncio.run(RevisionService(context, generator).run(1))

    assert generator.maximum_active == 2
    assert set(generator.scene_calls) == set(scene_ids)
    assert [scene.scene_id for scene in revised.scenes] == [
        scene.scene_id for scene in before.scenes
    ]
    assert all("已完成并发修订" in revised.scenes[index].summary for index in range(4))
    assert IssueLedgerService(context, 1).current_issues() == []


def test_partial_failure_keeps_aggregate_and_reuses_successful_records(tmp_path) -> None:
    context, _ = _prepared_project(tmp_path)
    scene_ids = _install_issues(context, 4)
    draft_path = context.paths.artifact("drafts", "film-01.json")
    base = read_model(draft_path, type(load_current_draft(context, 1)[0]))
    ledger_service = IssueLedgerService(context, 1)
    ledger_before = fingerprint(ledger_service.load())
    failed_scene = scene_ids[2]
    first = SceneAwareGenerator({failed_scene})

    with pytest.raises(Novel2ScriptError, match="聚合草稿和问题账本均未更新"):
        asyncio.run(RevisionService(context, first).run(1))

    assert fingerprint(read_model(draft_path, type(base))) == fingerprint(base)
    assert fingerprint(ledger_service.load()) == ledger_before
    assert RevisionService(context, None).records(1, failed_scene) == []
    assert sum(len(RevisionService(context, None).records(1, item)) for item in scene_ids) == 3

    retry = SceneAwareGenerator()
    revised = asyncio.run(RevisionService(context, retry).run(1))

    assert retry.scene_calls == Counter({failed_scene: 1})
    assert all("已完成并发修订" in revised.scenes[index].summary for index in range(4))
    assert ledger_service.current_issues() == []


def test_pending_batch_recovers_after_draft_write_before_ledger(tmp_path, monkeypatch) -> None:
    context, _ = _prepared_project(tmp_path)
    _install_issues(context, 2)
    original = IssueLedgerService.mark_resolved_batch
    attempts = 0

    def fail_once(self, *args, **kwargs):
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            raise OSError("模拟账本写入前中断")
        return original(self, *args, **kwargs)

    monkeypatch.setattr(IssueLedgerService, "mark_resolved_batch", fail_once)
    with pytest.raises(OSError, match="模拟账本写入前中断"):
        asyncio.run(RevisionService(context, SceneAwareGenerator()).run(1))

    journal_path = context.paths.artifact("drafts", "film-01", "revisions", "pending-batch.json")
    assert read_model(journal_path, RevisionBatchCommit).status == "prepared"
    recovery_generator = SceneAwareGenerator()

    recovered = asyncio.run(RevisionService(context, recovery_generator).run(1))

    assert recovery_generator.scene_calls == Counter()
    assert read_model(journal_path, RevisionBatchCommit).status == "committed"
    assert all("已完成并发修订" in scene.summary for scene in recovered.scenes[:2])
    assert IssueLedgerService(context, 1).current_issues() == []


@pytest.mark.parametrize("mode", ["pending", "orphan", "append-fault"])
def test_single_scene_pending_or_orphan_record_is_recovered(tmp_path, monkeypatch, mode) -> None:
    context = initialize_project(tmp_path / f"{mode}项目", "单场恢复")
    store = RevisionStore(context)
    scene = SceneDraft.model_validate(FakeGenerator._scene_draft())
    scene_path = context.paths.artifact("drafts", "film-01", "scenes", f"{scene.scene_id}.json")
    write_model(scene_path, scene)
    revised = scene.model_copy(update={"summary": "中断后恢复的场景。"}, deep=True)
    record = SceneRevisionRecord(
        revision_id=revision_id(scene.scene_id, 1),
        film_number=1,
        scene_id=scene.scene_id,
        version=1,
        created_at=datetime.now(UTC),
        input_scene_fingerprint=fingerprint(scene),
        scene=revised,
    )
    if mode == "append-fault":
        original = revision_store_module.write_model

        def fail_history_once(path, model):
            if path.name == "history.json":
                raise OSError("模拟历史索引写入中断")
            return original(path, model)

        monkeypatch.setattr(revision_store_module, "write_model", fail_history_once)
        with pytest.raises(OSError, match="历史索引写入中断"):
            store.append(store.load_history(1, scene.scene_id), record)
        monkeypatch.setattr(revision_store_module, "write_model", original)
    else:
        name = "pending.json" if mode == "pending" else f"{record.revision_id}.json"
        recovery_path = context.paths.artifact(
            "drafts", "film-01", "revisions", scene.scene_id, name
        )
        write_model(recovery_path, record)

    history = store.recover_history(1, scene.scene_id)

    assert history.latest_revision_id == record.revision_id
    assert store.latest_scene(history) == revised
    assert interrupted_recovery(record, scene, set(), "new-context") is None
    assert not context.paths.artifact(
        "drafts", "film-01", "revisions", scene.scene_id, "pending.json"
    ).exists()


def test_cache_never_reuses_revision_before_latest_branch(tmp_path) -> None:
    context = initialize_project(tmp_path / "分支项目", "分支缓存")
    store = RevisionStore(context)
    initial = SceneDraft.model_validate(FakeGenerator._scene_draft())
    write_model(
        context.paths.artifact("drafts", "film-01", "scenes", f"{initial.scene_id}.json"),
        initial,
    )
    history = store.load_history(1, initial.scene_id)
    first_scene = initial.model_copy(update={"summary": "第一条分支。"}, deep=True)
    first = _record(initial, first_scene, 1, "cached-input", "")
    store.append(history, first)
    rollback = _record(first_scene, initial, 2, "rollback-input", first.revision_id)
    rollback.action = "rollback"
    store.append(history, rollback)

    assert store.find_cached(history, "cached-input") is None


def _record(
    before: SceneDraft,
    after: SceneDraft,
    version: int,
    input_key: str,
    parent: str,
) -> SceneRevisionRecord:
    return SceneRevisionRecord(
        revision_id=revision_id(before.scene_id, version),
        film_number=1,
        scene_id=before.scene_id,
        version=version,
        created_at=datetime.now(UTC),
        input_fingerprint=input_key,
        input_scene_fingerprint=fingerprint(before),
        parent_revision_id=parent,
        scene=after,
    )


def _install_issues(context, count: int) -> list[str]:
    draft, _, _ = load_current_draft(context, 1)
    scene_ids = [scene.scene_id for scene in draft.scenes[:count]]
    issues = [
        ReviewIssue(
            origin="full_review",
            severity="warning",
            category="character",
            scene_id=scene_id,
            description=f"{scene_id} 的人物选择缺少可见过程。",
            suggested_fix="增加一次可见选择。",
        )
        for scene_id in scene_ids
    ]
    service = IssueLedgerService(context, 1)
    _, ledger = service.reconcile_scope(
        REVIEW_SCOPE,
        issues,
        datetime.now(UTC),
        fingerprint(draft),
    )
    report = read_model(service.report_path, ReviewReport)
    report.issues = service.current_issues(ledger)
    report.ledger_epoch = ledger.current_epoch
    report.draft_fingerprint = ledger.current_draft_fingerprint
    report.completed_scopes = service.completed_scopes(ledger)
    write_model(service.report_path, report)
    refresh_stamp(service.report_path)
    return scene_ids


def _prepared_project(tmp_path):
    root = tmp_path / "并发修订项目"
    source = tmp_path / "原著.txt"
    source.write_text("第一章 出发\n林舟离乡。\n第二章 归来\n林舟归来。", encoding="utf-8")
    context = initialize_project(root, "并发修订")
    generator = FakeGenerator()
    IngestService(context).run(source)
    asyncio.run(AnalyzeService(context, generator).run())
    asyncio.run(PlanningService(context, generator).run(films=2, runtime=110))
    PlanningService(context).approve("candidate-01")
    asyncio.run(OutlineService(context, generator).run())
    for film_number in (1, 2):
        ApprovalService(context).approve(film_number, "treatment")
        ApprovalService(context).approve(film_number, "scene_cards")
    asyncio.run(ContinuityService(context, generator).run())
    asyncio.run(DraftService(context, generator).run(1))
    asyncio.run(ReviewService(context, generator).run(1))
    context.config.processing.concurrency = 2
    context.config.processing.min_concurrency = 1
    return context, generator
