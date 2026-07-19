"""有界并发执行场景修订，并原子收口整部聚合草稿。"""

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from novel2script.application.helpers import ProgressCallback, no_progress
from novel2script.application.issues import IssueLedgerService
from novel2script.application.revision_batch_integrity import (
    revision_batch_id,
    validate_batch_integrity,
    validate_entry_integrity,
)
from novel2script.application.revision_batch_rebase import restore_base_histories
from novel2script.application.revision_store import RevisionStore
from novel2script.application.revision_supersession import (
    SupersedeMode,
    review_supersession_mode,
)
from novel2script.domain.adaptation import SceneCard
from novel2script.domain.revision import (
    IssueLedger,
    RevisionBatchCommit,
    RevisionBatchEntry,
    SceneRevisionRecord,
)
from novel2script.domain.screenplay import FilmDraft, ReviewIssue, ReviewReport, SceneDraft
from novel2script.errors import Novel2ScriptError
from novel2script.infrastructure.cache import fingerprint, refresh_stamp
from novel2script.infrastructure.json_store import read_model, write_model
from novel2script.infrastructure.locking import project_write_lock
from novel2script.infrastructure.project import ProjectContext, mark_stage


@dataclass(frozen=True, slots=True)
class RevisionTarget:
    """一场修订所需的不可变输入快照。"""

    scene: SceneDraft
    card: SceneCard
    issues: tuple[ReviewIssue, ...]

    @property
    def issue_ids(self) -> set[str]:
        return {issue.issue_id for issue in self.issues}

    @property
    def scene_id(self) -> str:
        return self.scene.scene_id


type RevisionRunner = Callable[[RevisionTarget], Awaitable[SceneRevisionRecord]]


async def execute_revision_targets(
    targets: list[RevisionTarget],
    concurrency: int,
    runner: RevisionRunner,
    progress: ProgressCallback = no_progress,
) -> list[SceneRevisionRecord]:
    """不同场景有界并发；任一失败只保留单场不可变记录。"""

    scene_ids = [target.scene_id for target in targets]
    if len(scene_ids) != len(set(scene_ids)):
        raise Novel2ScriptError("同一修订批次不能重复调度同一场景。")
    semaphore = asyncio.Semaphore(concurrency)
    completed = 0

    async def execute(target: RevisionTarget) -> SceneRevisionRecord:
        nonlocal completed
        async with semaphore:
            record = await runner(target)
        completed += 1
        progress(f"场景修订完成 {completed}/{len(targets)}：{target.scene_id}")
        return record

    raw_results = await asyncio.gather(
        *(execute(target) for target in targets),
        return_exceptions=True,
    )
    failures: list[tuple[str, BaseException]] = []
    records: list[SceneRevisionRecord] = []
    for target, result in zip(targets, raw_results, strict=True):
        if isinstance(result, BaseException):
            failures.append((target.scene_id, result))
        else:
            records.append(result)
    if failures:
        details = "；".join(
            f"{scene_id}: {type(error).__name__}: {error}" for scene_id, error in failures[:6]
        )
        message = f"{len(failures)} 场修订失败，聚合草稿和问题账本均未更新：{details}"
        first = failures[0][1]
        if isinstance(first, Exception):
            raise Novel2ScriptError(message) from first
        raise Novel2ScriptError(message)
    return records


class RevisionBatchCoordinator:
    """用 pending 日志把完整草稿写入和问题关闭收束为可恢复事务。"""

    def __init__(
        self,
        context: ProjectContext,
        store: RevisionStore,
        progress: ProgressCallback = no_progress,
    ) -> None:
        self.context = context
        self.store = store
        self.progress = progress

    def recover_pending(self, film_number: int) -> FilmDraft | None:
        """在审查报告因草稿写入而过期前，完成上次未收口批次。"""

        path = self._journal_path(film_number)
        if not path.exists():
            return None
        batch = read_model(path, RevisionBatchCommit)
        if batch.status == "committed":
            if batch.schema_version == 2:
                validate_batch_integrity(batch)
                with project_write_lock(self.context):
                    write_model(self._audit_path(batch), batch)
            return None
        validate_batch_integrity(batch)
        with project_write_lock(self.context):
            if batch.status == "superseded":
                write_model(self._audit_path(batch), batch)
                return None
            if batch.status == "superseding":
                self._complete_supersession(batch)
                return None
            mode = review_supersession_mode(self.context, batch)
            if mode is not None:
                self._verify_entries(batch)
                self._supersede(batch, mode)
                self.progress(f"第 {film_number} 部旧修订批次已由权威审查取代")
                return None
            result = self._finish(batch)
        self.progress(f"已恢复第 {film_number} 部未完成的整批修订提交")
        return result

    def commit(
        self,
        base_draft: FilmDraft,
        result_draft: FilmDraft,
        report: ReviewReport,
        ledger: IssueLedger,
        records: list[SceneRevisionRecord],
        target_issue_ids: dict[str, set[str]],
    ) -> FilmDraft:
        """准备完整提交日志；只有全部单场任务成功后才会调用。"""

        if not records:
            return base_draft
        result_draft.generated_at = datetime.now(UTC)
        entries: list[RevisionBatchEntry] = []
        for record in records:
            if record.scene_id not in target_issue_ids:
                raise Novel2ScriptError(f"{record.scene_id} 缺少本批目标问题集合。")
            targets = sorted(target_issue_ids[record.scene_id])
            entries.append(
                RevisionBatchEntry(
                    scene_id=record.scene_id,
                    revision_id=record.revision_id,
                    scene_fingerprint=fingerprint(record.scene),
                    target_issue_ids=targets,
                    resolved_issue_ids=sorted(set(record.resolved_issue_ids) & set(targets)),
                )
            )
        base_fingerprint = fingerprint(base_draft)
        report_fingerprint = fingerprint(report)
        ledger_fingerprint = fingerprint(ledger)
        result_fingerprint = fingerprint(result_draft)
        batch = RevisionBatchCommit(
            batch_id="",
            film_number=base_draft.film_number,
            prepared_at=datetime.now(UTC),
            base_draft_fingerprint=base_fingerprint,
            result_draft_fingerprint=result_fingerprint,
            report_fingerprint=report_fingerprint,
            ledger_epoch=ledger.current_epoch,
            ledger_draft_fingerprint=ledger.current_draft_fingerprint,
            ledger_fingerprint=ledger_fingerprint,
            entries=entries,
            draft=result_draft,
        )
        batch.batch_id = revision_batch_id(batch)
        with project_write_lock(self.context):
            validate_batch_integrity(batch)
            self._verify_prepare_baseline(batch)
            self._verify_entries(batch)
            write_model(self._journal_path(batch.film_number), batch)
            return self._finish(batch)

    def _finish(self, batch: RevisionBatchCommit) -> FilmDraft:
        validate_batch_integrity(batch)
        self._verify_entries(batch)
        draft_path = self._draft_path(batch.film_number)
        current = read_model(draft_path, FilmDraft)
        current_fingerprint = fingerprint(current)
        if current_fingerprint == batch.base_draft_fingerprint:
            self._verify_prepare_baseline(batch)
            write_model(draft_path, batch.draft)
        elif current_fingerprint != batch.result_draft_fingerprint:
            raise Novel2ScriptError("待恢复批次的聚合草稿已被其他任务修改。")
        refresh_stamp(draft_path)
        ledger_service = IssueLedgerService(self.context, batch.film_number)
        ledger_service.mark_resolved_batch(
            self._claims(batch),
            expected_epoch=batch.ledger_epoch,
            expected_draft_fingerprint=batch.ledger_draft_fingerprint,
        )
        mark_stage(
            self.context,
            "drafted",
            draft_path,
            f"第 {batch.film_number} 部并发定点修订 {len(batch.entries)} 场",
        )
        batch.status = "committed"
        batch.committed_at = datetime.now(UTC)
        write_model(self._journal_path(batch.film_number), batch)
        write_model(self._audit_path(batch), batch)
        return batch.draft

    def _verify_prepare_baseline(self, batch: RevisionBatchCommit) -> None:
        current_draft = read_model(self._draft_path(batch.film_number), FilmDraft)
        if fingerprint(current_draft) != batch.base_draft_fingerprint:
            raise Novel2ScriptError("修订期间聚合草稿基线已经变化，拒绝提交。")
        ledger_service = IssueLedgerService(self.context, batch.film_number)
        ledger = ledger_service.load()
        if fingerprint(ledger) != batch.ledger_fingerprint:
            raise Novel2ScriptError("修订期间问题账本已经变化，拒绝提交。")
        report = read_model(ledger_service.report_path, ReviewReport)
        if fingerprint(report) != batch.report_fingerprint:
            raise Novel2ScriptError("修订期间审查报告已经变化，拒绝提交。")
        ledger_service.validate_resolved_batch(
            self._claims(batch),
            expected_epoch=batch.ledger_epoch,
            expected_draft_fingerprint=batch.ledger_draft_fingerprint,
        )

    def _verify_entries(self, batch: RevisionBatchCommit) -> None:
        scenes = {scene.scene_id: scene for scene in batch.draft.scenes}
        for entry in batch.entries:
            history = self.store.recover_history(batch.film_number, entry.scene_id)
            if history.latest_revision_id != entry.revision_id:
                raise Novel2ScriptError(f"{entry.scene_id} 的最新修订版本与批次不一致。")
            record = self.store.read_record(history, entry.revision_id)
            validate_entry_integrity(entry, record, scenes.get(entry.scene_id))

    @staticmethod
    def _claims(batch: RevisionBatchCommit) -> list[tuple[list[str], str]]:
        return [(entry.resolved_issue_ids, entry.revision_id) for entry in batch.entries]

    def _supersede(self, batch: RevisionBatchCommit, mode: SupersedeMode) -> None:
        batch.status = "superseding"
        batch.superseded_at = datetime.now(UTC)
        batch.supersede_mode = mode
        batch.supersede_reason = "当前草稿的权威审查已更新，旧修订批次不再适用。"
        write_model(self._journal_path(batch.film_number), batch)
        write_model(self._audit_path(batch), batch)
        self._complete_supersession(batch)

    def _complete_supersession(self, batch: RevisionBatchCommit) -> None:
        if batch.supersede_mode == "base_review":
            restore_base_histories(self.context, self.store, batch)
        batch.status = "superseded"
        batch.supersession_completed_at = datetime.now(UTC)
        write_model(self._journal_path(batch.film_number), batch)
        write_model(self._audit_path(batch), batch)

    def _draft_path(self, film_number: int) -> Path:
        return self.context.paths.artifact("drafts", f"film-{film_number:02d}.json")

    def _journal_path(self, film_number: int) -> Path:
        return self.context.paths.artifact(
            "drafts",
            f"film-{film_number:02d}",
            "revisions",
            "pending-batch.json",
        )

    def _audit_path(self, batch: RevisionBatchCommit) -> Path:
        return self.context.paths.artifact(
            "drafts",
            f"film-{batch.film_number:02d}",
            "revisions",
            "batches",
            f"{batch.batch_id}.json",
        )
