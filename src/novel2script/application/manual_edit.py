"""带版本基线保护的单场人工导出、导入和自动回归审查。"""

from datetime import UTC, datetime
from pathlib import Path

from novel2script.application.artifacts import load_current_draft
from novel2script.application.helpers import ProgressCallback, no_progress
from novel2script.application.issues import IssueLedgerService
from novel2script.application.review import ReviewService
from novel2script.application.revision_store import RevisionStore, revision_id, scene_diff
from novel2script.domain.revision import (
    SceneEditImportResult,
    SceneEditPackage,
    SceneRevisionRecord,
)
from novel2script.domain.screenplay import FilmDraft, SceneDraft
from novel2script.errors import Novel2ScriptError
from novel2script.infrastructure.cache import fingerprint, refresh_stamp
from novel2script.infrastructure.json_store import read_model, write_model
from novel2script.infrastructure.locking import project_write_lock
from novel2script.infrastructure.project import ProjectContext, mark_stage
from novel2script.llm import StructuredGenerator

MANUAL_EDIT_VERSION = "manual-scene-edit-v1"


class ManualSceneEditService:
    """让人工修改与模型修订共享同一不可变场景版本链。"""

    def __init__(
        self,
        context: ProjectContext,
        generator: StructuredGenerator | None = None,
        progress: ProgressCallback = no_progress,
    ) -> None:
        self.context = context
        self.generator = generator
        self.progress = progress
        self.store = RevisionStore(context)

    def export_scene(
        self,
        film_number: int,
        scene_id: str,
        output: Path | None = None,
    ) -> Path:
        """导出带当前版本指纹的单场 JSON 编辑包。"""

        draft, _, _ = load_current_draft(self.context, film_number)
        current = self._scene(draft, scene_id)
        history = self.store.bootstrap_current(
            self.store.load_history(film_number, scene_id),
            current,
        )
        latest = self.store.latest_scene(history)
        if latest is not None and latest != current:
            raise Novel2ScriptError(f"{scene_id} 的汇总剧本与修订链不一致，不能安全导出。")
        package = SceneEditPackage(
            film_number=film_number,
            scene_id=scene_id,
            exported_at=datetime.now(UTC),
            base_revision_id=history.latest_revision_id or "initial",
            base_scene_fingerprint=fingerprint(current),
            scene=current.model_copy(deep=True),
        )
        path = output or self.context.paths.output / "edits" / f"{scene_id}.edit.json"
        write_model(path.expanduser().resolve(), package)
        return path.expanduser().resolve()

    async def import_scene(
        self,
        film_number: int,
        scene_id: str,
        package_path: Path,
        note: str,
        resolved_issue_ids: list[str] | None = None,
    ) -> SceneEditImportResult:
        """校验并入链人工修改，然后立即重跑完整审查。"""

        if self.generator is None:
            raise Novel2ScriptError("导入人工精修后重新审查需要模型生成器。")
        if not note.strip():
            raise Novel2ScriptError("导入人工精修必须使用 --note 记录修改目的。")
        package = read_model(package_path.expanduser().resolve(), SceneEditPackage)
        if package.film_number != film_number or package.scene_id != scene_id:
            raise Novel2ScriptError("编辑包中的电影编号或场景 ID 与命令参数不一致。")
        with project_write_lock(self.context):
            draft, outline, _ = load_current_draft(self.context, film_number)
            current = self._scene(draft, scene_id)
            card = next((item for item in outline.scenes if item.scene_id == scene_id), None)
            if card is None:
                raise Novel2ScriptError(f"当前场景卡不存在：{scene_id}")
            self._validate_package(
                package,
                current,
                card.heading,
                {ref.chunk_id for ref in card.source_refs},
            )
            issue_ids = resolved_issue_ids or []
            ledger = IssueLedgerService(self.context, film_number)
            known_ids = {entry.issue.issue_id for entry in ledger.load().entries}
            unknown_ids = set(issue_ids) - known_ids
            if unknown_ids:
                raise Novel2ScriptError(f"编辑包声明了未知问题：{sorted(unknown_ids)}")
            record = self._append_revision(draft, current, package.scene, note, issue_ids)
            ledger.mark_resolved(issue_ids, record.revision_id)
        report = await ReviewService(self.context, self.generator, self.progress).run(film_number)
        return SceneEditImportResult(
            film_number=film_number,
            scene_id=scene_id,
            revision_id=record.revision_id,
            review_round=report.review_round,
            issue_count=len(report.issues),
            regressed_issue_ids=[
                issue.issue_id for issue in report.issues if issue.status == "regressed"
            ],
        )

    def _append_revision(
        self,
        draft: FilmDraft,
        current: SceneDraft,
        edited: SceneDraft,
        note: str,
        issue_ids: list[str],
    ) -> SceneRevisionRecord:
        history = self.store.bootstrap_current(
            self.store.load_history(draft.film_number, current.scene_id),
            current,
        )
        latest = self.store.latest_scene(history)
        if latest is not None and latest != current:
            raise Novel2ScriptError(f"{current.scene_id} 的汇总剧本与修订链不一致。")
        version = len(history.revisions) + 1
        record = SceneRevisionRecord(
            revision_id=revision_id(current.scene_id, version),
            film_number=draft.film_number,
            scene_id=current.scene_id,
            version=version,
            created_at=datetime.now(UTC),
            action="manual",
            input_fingerprint=fingerprint(MANUAL_EDIT_VERSION, current, edited, note),
            input_scene_fingerprint=fingerprint(current),
            input_issue_ids=sorted(issue_ids),
            parent_revision_id=history.latest_revision_id,
            resolved_issue_ids=issue_ids,
            change_summary=note.strip(),
            unified_diff=scene_diff(current, edited, version - 1, version),
            scene=edited.model_copy(deep=True),
        )
        self.store.append(history, record)
        draft.scenes = [
            record.scene if item.scene_id == current.scene_id else item for item in draft.scenes
        ]
        draft.generated_at = datetime.now(UTC)
        path = self.context.paths.artifact("drafts", f"film-{draft.film_number:02d}.json")
        write_model(path, draft)
        refresh_stamp(path)
        mark_stage(
            self.context,
            "drafted",
            path,
            f"人工精修 {current.scene_id}：{note.strip()}",
        )
        return record

    @staticmethod
    def _validate_package(
        package: SceneEditPackage,
        current: SceneDraft,
        expected_heading: str,
        allowed_ref_ids: set[str],
    ) -> None:
        if package.base_scene_fingerprint != fingerprint(current):
            raise Novel2ScriptError("编辑包基线已经过期，请重新导出当前场景后再编辑。")
        if package.scene.scene_id != current.scene_id:
            raise Novel2ScriptError("不能通过人工编辑改变 scene_id。")
        if package.scene.heading != expected_heading:
            raise Novel2ScriptError("不能通过人工编辑改变已批准的场景标题。")
        refs = list(package.scene.source_refs)
        for block in package.scene.blocks:
            refs.extend(getattr(block, "source_refs", []))
        unknown_refs = {ref.chunk_id for ref in refs} - allowed_ref_ids
        if unknown_refs:
            raise Novel2ScriptError(f"人工编辑加入了场景卡没有依据的引用：{sorted(unknown_refs)}")

    @staticmethod
    def _scene(draft: FilmDraft, scene_id: str) -> SceneDraft:
        scene = next((item for item in draft.scenes if item.scene_id == scene_id), None)
        if scene is None:
            raise Novel2ScriptError(f"第 {draft.film_number} 部不存在场景：{scene_id}")
        return scene
