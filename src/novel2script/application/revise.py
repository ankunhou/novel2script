"""基于最新场景版本定点修订，并保留不可变版本链。"""

from datetime import UTC, datetime

from novel2script.application.artifacts import load_current_draft, load_current_review
from novel2script.application.fingerprints import revision_recovery_fingerprint
from novel2script.application.helpers import ProgressCallback, no_progress
from novel2script.application.issues import IssueLedgerService
from novel2script.application.revision_batch import (
    RevisionBatchCoordinator,
    RevisionTarget,
    execute_revision_targets,
)
from novel2script.application.revision_recovery import interrupted_recovery
from novel2script.application.revision_review_state import validate_review_state
from novel2script.application.revision_selection import select_revision_issues
from novel2script.application.revision_store import RevisionStore, revision_id, scene_diff
from novel2script.application.source_refs import enforce_scene_source_refs
from novel2script.domain.adaptation import SceneCard
from novel2script.domain.revision import SceneRevisionHistory, SceneRevisionRecord
from novel2script.domain.screenplay import (
    FilmDraft,
    ReviewIssue,
    RevisedScene,
    SceneDraft,
)
from novel2script.errors import Novel2ScriptError
from novel2script.infrastructure.cache import (
    fingerprint,
    generation_fingerprint,
    refresh_stamp,
)
from novel2script.infrastructure.json_store import write_model
from novel2script.infrastructure.project import ProjectContext, mark_stage
from novel2script.llm import StructuredGenerator
from novel2script.prompts import COMMON_SYSTEM
from novel2script.prompts.screenplay import REVISION_PROMPT_VERSION, revision_prompt


class RevisionService:
    """让每次修订以上一版本为输入，并提供历史、差异和回滚。"""

    def __init__(
        self,
        context: ProjectContext,
        generator: StructuredGenerator | None,
        progress: ProgressCallback = no_progress,
    ) -> None:
        self.context = context
        self.generator = generator
        self.progress = progress
        self.store = RevisionStore(context)

    async def run(
        self,
        film_number: int,
        include_info: bool = False,
        force: bool = False,
        only_errors: bool = False,
    ) -> FilmDraft:
        """按场景聚合未关闭问题，一场一次调用修订模型。"""

        coordinator = RevisionBatchCoordinator(self.context, self.store, self.progress)
        recovered = coordinator.recover_pending(film_number)
        if recovered is not None:
            return recovered
        report, draft, outline = load_current_review(self.context, film_number)
        base_draft = draft.model_copy(deep=True)
        ledger_service = IssueLedgerService(self.context, film_number)
        ledger = ledger_service.load()
        validate_review_state(report, ledger, ledger_service, fingerprint(draft))
        issues_by_scene = select_revision_issues(
            ledger_service.current_issues(ledger),
            include_info=include_info,
            only_errors=only_errors,
        )
        if not issues_by_scene:
            self.progress(f"第 {film_number} 部没有需要自动修订的问题")
            return draft

        cards = {card.scene_id: card for card in outline.scenes}
        scenes = {scene.scene_id: scene for scene in draft.scenes}
        missing = sorted(set(issues_by_scene) - (set(cards) & set(scenes)))
        if missing:
            raise Novel2ScriptError(f"审查问题引用了不存在的场景或场景卡：{missing}")
        targets = [
            RevisionTarget(
                scene=scene.model_copy(deep=True),
                card=cards[scene.scene_id].model_copy(deep=True),
                issues=tuple(
                    sorted(issues_by_scene[scene.scene_id], key=lambda item: item.issue_id)
                ),
            )
            for scene in draft.scenes
            if scene.scene_id in issues_by_scene
        ]

        async def run_target(target: RevisionTarget) -> SceneRevisionRecord:
            return await self._resolve_target(film_number, target, force)

        records = await execute_revision_targets(
            targets,
            self.context.config.processing.concurrency,
            run_target,
            self.progress,
        )
        for record in records:
            scenes[record.scene_id] = record.scene
        draft.scenes = [scenes[scene.scene_id] for scene in draft.scenes]
        target_issue_ids = {target.scene_id: target.issue_ids for target in targets}
        return coordinator.commit(
            base_draft,
            draft,
            report,
            ledger,
            records,
            target_issue_ids,
        )

    def load_history(self, film_number: int, scene_id: str) -> SceneRevisionHistory:
        """读取某场版本索引；尚未修订时返回空索引。"""

        return self.store.load_history(film_number, scene_id)

    def records(self, film_number: int, scene_id: str) -> list[SceneRevisionRecord]:
        """按版本号返回不可变修订记录。"""

        return self.store.records(film_number, scene_id)

    def diff(
        self,
        film_number: int,
        scene_id: str,
        from_version: int,
        to_version: int,
    ) -> str:
        """返回任意两个版本（0 表示初稿）的统一差异。"""

        return self.store.diff(film_number, scene_id, from_version, to_version)

    def rollback(
        self,
        film_number: int,
        scene_id: str,
        target_version: int,
        note: str = "",
    ) -> SceneRevisionRecord:
        """把指定旧版本恢复为一个新版本，历史本身不被改写。"""

        draft, _, _ = load_current_draft(self.context, film_number)
        scenes = {scene.scene_id: scene for scene in draft.scenes}
        if scene_id not in scenes:
            raise Novel2ScriptError(f"第 {film_number} 部不存在场景：{scene_id}")
        history = self.store.recover_history(film_number, scene_id)
        current = self.store.latest_scene(history) or scenes[scene_id]
        target = self.store.scene_at(film_number, scene_id, target_version)
        version = len(history.revisions) + 1
        target_id = "initial" if target_version == 0 else history.revisions[target_version - 1]
        record = SceneRevisionRecord(
            revision_id=revision_id(scene_id, version),
            film_number=film_number,
            scene_id=scene_id,
            version=version,
            created_at=datetime.now(UTC),
            action="rollback",
            input_scene_fingerprint=fingerprint(current),
            parent_revision_id=history.latest_revision_id,
            restored_from_revision_id=target_id,
            change_summary=note or f"恢复到版本 {target_version}",
            unified_diff=scene_diff(current, target, version - 1, version),
            scene=target.model_copy(deep=True),
        )
        self.store.append(history, record)
        scenes[scene_id] = record.scene
        draft.scenes = [scenes[scene.scene_id] for scene in draft.scenes]
        self._save_draft(draft, 1, detail=f"回滚 {scene_id} 到版本 {target_version}")
        return record

    async def _resolve_target(
        self,
        film_number: int,
        target: RevisionTarget,
        force: bool,
    ) -> SceneRevisionRecord:
        aggregate_scene = target.scene
        issues = list(target.issues)
        history = self.store.bootstrap_current(
            self.store.load_history(film_number, target.scene_id),
            aggregate_scene,
        )
        recovery_key = self._input_fingerprint(aggregate_scene, issues, target.card)
        recovery_context = revision_recovery_fingerprint(
            self.context,
            aggregate_scene,
            target.card,
        )
        latest = self.store.latest_scene(history)
        record = None
        if latest is not None and latest != aggregate_scene:
            record = self.store.find_cached(history, recovery_key)
            if record is None:
                latest_record = self.store.read_record(history, history.latest_revision_id)
                record = interrupted_recovery(
                    latest_record,
                    aggregate_scene,
                    {issue.issue_id for issue in issues},
                    recovery_context,
                )
            if record is None:
                raise Novel2ScriptError(
                    f"{target.scene_id} 的汇总场景与版本链不一致，无法安全恢复；"
                    "请先检查修订历史和当前剧本。"
                )
        current = latest or aggregate_scene
        input_key = self._input_fingerprint(current, issues, target.card)
        if record is None and not force:
            record = self.store.find_cached(history, input_key)
        if record is None:
            return await self._revise_scene(
                film_number,
                current,
                issues,
                target.card,
                history,
                input_key,
                revision_recovery_fingerprint(self.context, current, target.card),
            )
        self.progress(f"复用 {target.scene_id} 的第 {record.version} 版修订")
        return record

    async def _revise_scene(
        self,
        film_number: int,
        current: SceneDraft,
        issues: list[ReviewIssue],
        card: SceneCard,
        history: SceneRevisionHistory,
        input_key: str,
        input_context_key: str,
    ) -> SceneRevisionRecord:
        self.progress(f"修订 {current.scene_id}，处理 {len(issues)} 个问题")
        if self.generator is None:
            raise Novel2ScriptError("执行场景修订需要模型生成器。")
        revised = await self.generator.generate(
            RevisedScene,
            system=COMMON_SYSTEM,
            prompt=revision_prompt(current, issues, card),
            creative=True,
        )
        revised.scene.scene_id = current.scene_id
        revised.scene.heading = card.heading
        enforce_scene_source_refs(revised.scene, card.source_refs)
        target_ids = {issue.issue_id for issue in issues}
        resolved = [item for item in revised.resolved_issue_ids if item in target_ids]
        version = len(history.revisions) + 1
        record = SceneRevisionRecord(
            revision_id=revision_id(current.scene_id, version),
            film_number=film_number,
            scene_id=current.scene_id,
            version=version,
            created_at=datetime.now(UTC),
            input_fingerprint=input_key,
            input_context_fingerprint=input_context_key,
            input_scene_fingerprint=fingerprint(current),
            input_issue_ids=sorted(target_ids),
            parent_revision_id=history.latest_revision_id,
            resolved_issue_ids=resolved,
            change_summary=revised.change_summary,
            unified_diff=scene_diff(current, revised.scene, version - 1, version),
            scene=revised.scene,
        )
        self.store.append(history, record)
        return record

    def _save_draft(self, draft: FilmDraft, count: int, detail: str = "") -> None:
        path = self.context.paths.artifact("drafts", f"film-{draft.film_number:02d}.json")
        draft.generated_at = datetime.now(UTC)
        write_model(path, draft)
        refresh_stamp(path)
        mark_stage(
            self.context,
            "drafted",
            path,
            detail or f"第 {draft.film_number} 部定点修订 {count} 场",
        )

    def _input_fingerprint(
        self,
        scene: SceneDraft,
        issues: list[ReviewIssue],
        card: SceneCard,
    ) -> str:
        return generation_fingerprint(
            RevisedScene,
            REVISION_PROMPT_VERSION,
            scene,
            issues,
            card,
            self.context.config.model,
        )
