"""场景修订版本的不可变本地存储。"""

from datetime import UTC, datetime
from pathlib import Path

from novel2script.application.revision_diff import scene_diff
from novel2script.application.revision_recovery import expected_revision_id, validate_recovery
from novel2script.domain.revision import SceneRevisionHistory, SceneRevisionRecord
from novel2script.domain.screenplay import SceneDraft
from novel2script.errors import Novel2ScriptError
from novel2script.infrastructure.cache import fingerprint
from novel2script.infrastructure.json_store import read_model, write_model
from novel2script.infrastructure.locking import project_write_lock
from novel2script.infrastructure.project import ProjectContext


class RevisionStore:
    """集中维护初稿快照、版本索引和不可变记录路径。"""

    def __init__(self, context: ProjectContext) -> None:
        self.context = context

    def load_history(self, film_number: int, scene_id: str) -> SceneRevisionHistory:
        path = self._history_path(film_number, scene_id)
        if path.exists():
            return read_model(path, SceneRevisionHistory)
        return SceneRevisionHistory(film_number=film_number, scene_id=scene_id)

    def records(self, film_number: int, scene_id: str) -> list[SceneRevisionRecord]:
        history = self.load_history(film_number, scene_id)
        return [self.read_record(history, revision_id) for revision_id in history.revisions]

    def latest_scene(self, history: SceneRevisionHistory) -> SceneDraft | None:
        if not history.latest_revision_id:
            return None
        return self.read_record(history, history.latest_revision_id).scene

    def bootstrap_current(
        self,
        history: SceneRevisionHistory,
        current: SceneDraft,
    ) -> SceneRevisionHistory:
        """升级旧项目时，把已存在的平面修订作为第一版纳入链。"""

        history = self.recover_history(history.film_number, history.scene_id)
        if history.revisions:
            return history
        initial = read_model(
            self._draft_scene_path(history.film_number, history.scene_id),
            SceneDraft,
        )
        if initial == current:
            return history
        record = SceneRevisionRecord(
            revision_id=revision_id(history.scene_id, 1),
            film_number=history.film_number,
            scene_id=history.scene_id,
            version=1,
            created_at=datetime.now(UTC),
            action="migration",
            input_scene_fingerprint=fingerprint(initial),
            change_summary="迁移版本链建立前的当前场景",
            unified_diff=scene_diff(initial, current, 0, 1),
            scene=current.model_copy(deep=True),
        )
        self.append(history, record)
        return history

    def find_cached(
        self,
        history: SceneRevisionHistory,
        input_key: str,
    ) -> SceneRevisionRecord | None:
        """只复用最新版本，避免从回滚前的旧分支跳回历史结果。"""

        if not history.latest_revision_id:
            return None
        record = self.read_record(history, history.latest_revision_id)
        if record.action == "revise" and record.input_fingerprint == input_key:
            return record
        return None

    def recover_history(self, film_number: int, scene_id: str) -> SceneRevisionHistory:
        """补全中断在记录文件与历史索引之间的单场事务。"""

        with project_write_lock(self.context):
            history = self.load_history(film_number, scene_id)
            history = self._restore_initial_fingerprint(history)
            pending_path = self._pending_path(film_number, scene_id)
            if pending_path.exists():
                pending = read_model(pending_path, SceneRevisionRecord)
                history = self._adopt_record(history, pending)
                pending_path.unlink(missing_ok=True)
                return history
            orphan_path = self._record_path(
                film_number,
                scene_id,
                expected_revision_id(scene_id, len(history.revisions) + 1),
            )
            if orphan_path.exists():
                history = self._adopt_record(
                    history,
                    read_model(orphan_path, SceneRevisionRecord),
                )
            return history

    def append(
        self,
        history: SceneRevisionHistory,
        record: SceneRevisionRecord,
    ) -> None:
        with project_write_lock(self.context):
            current = self.recover_history(record.film_number, record.scene_id)
            if (
                current.revisions != history.revisions
                or current.latest_revision_id != history.latest_revision_id
            ):
                raise Novel2ScriptError(
                    f"{record.scene_id} 的修订历史已被另一任务更新，请重新加载后再修订。"
                )
            record_path = self._record_path(
                record.film_number,
                record.scene_id,
                record.revision_id,
            )
            if record_path.exists():
                raise Novel2ScriptError(f"修订版本已存在，拒绝覆盖：{record.revision_id}")
            if not current.revisions:
                initial = read_model(
                    self._draft_scene_path(record.film_number, record.scene_id),
                    SceneDraft,
                )
                write_model(
                    self._history_initial_path(record.film_number, record.scene_id),
                    initial,
                )
                current.initial_fingerprint = fingerprint(initial)
            write_model(self._pending_path(record.film_number, record.scene_id), record)
            write_model(record_path, record)
            current.revisions.append(record.revision_id)
            current.latest_revision_id = record.revision_id
            write_model(self._history_path(record.film_number, record.scene_id), current)
            self._pending_path(record.film_number, record.scene_id).unlink(missing_ok=True)
            history.initial_fingerprint = current.initial_fingerprint
            history.revisions = list(current.revisions)
            history.latest_revision_id = current.latest_revision_id

    def _adopt_record(
        self,
        history: SceneRevisionHistory,
        record: SceneRevisionRecord,
    ) -> SceneRevisionHistory:
        """校验父版本和输入场景后，把完整孤儿记录接回索引。"""

        if record.revision_id in history.revisions:
            if history.latest_revision_id != record.revision_id:
                raise Novel2ScriptError(f"{record.scene_id} 的待恢复修订不是最新版本。")
            stored = self.read_record(history, record.revision_id)
            if stored != record:
                raise Novel2ScriptError(f"{record.revision_id} 的待恢复内容与记录冲突。")
            return history
        current = self.latest_scene(history)
        if current is None:
            initial_path = self._history_initial_path(history.film_number, history.scene_id)
            source_path = (
                initial_path
                if initial_path.exists()
                else self._draft_scene_path(
                    history.film_number,
                    history.scene_id,
                )
            )
            current = read_model(source_path, SceneDraft)
        validate_recovery(history, record, current)
        record_path = self._record_path(
            record.film_number,
            record.scene_id,
            record.revision_id,
        )
        if record_path.exists():
            if read_model(record_path, SceneRevisionRecord) != record:
                raise Novel2ScriptError(f"{record.revision_id} 的孤儿记录内容冲突。")
        else:
            write_model(record_path, record)
        if not history.revisions:
            initial_path = self._history_initial_path(history.film_number, history.scene_id)
            if not initial_path.exists():
                write_model(initial_path, current)
            history.initial_fingerprint = fingerprint(read_model(initial_path, SceneDraft))
        history.revisions.append(record.revision_id)
        history.latest_revision_id = record.revision_id
        write_model(self._history_path(history.film_number, history.scene_id), history)
        return history

    def _restore_initial_fingerprint(
        self,
        history: SceneRevisionHistory,
    ) -> SceneRevisionHistory:
        initial_path = self._history_initial_path(history.film_number, history.scene_id)
        if history.revisions or history.initial_fingerprint or not initial_path.exists():
            return history
        history.initial_fingerprint = fingerprint(read_model(initial_path, SceneDraft))
        write_model(self._history_path(history.film_number, history.scene_id), history)
        return history

    def scene_at(self, film_number: int, scene_id: str, version: int) -> SceneDraft:
        if version == 0:
            history_initial = self._history_initial_path(film_number, scene_id)
            path = (
                history_initial
                if history_initial.exists()
                else self._draft_scene_path(film_number, scene_id)
            )
            return read_model(path, SceneDraft)
        history = self.load_history(film_number, scene_id)
        if version < 1 or version > len(history.revisions):
            raise Novel2ScriptError(f"{scene_id} 不存在版本 {version}")
        return self.read_record(history, history.revisions[version - 1]).scene

    def diff(
        self,
        film_number: int,
        scene_id: str,
        from_version: int,
        to_version: int,
    ) -> str:
        before = self.scene_at(film_number, scene_id, from_version)
        after = self.scene_at(film_number, scene_id, to_version)
        return scene_diff(before, after, from_version, to_version)

    def read_record(
        self,
        history: SceneRevisionHistory,
        revision_id: str,
    ) -> SceneRevisionRecord:
        return read_model(
            self._record_path(history.film_number, history.scene_id, revision_id),
            SceneRevisionRecord,
        )

    def _history_path(self, film_number: int, scene_id: str) -> Path:
        return self.context.paths.artifact(
            "drafts", f"film-{film_number:02d}", "revisions", scene_id, "history.json"
        )

    def _record_path(self, film_number: int, scene_id: str, revision_id: str) -> Path:
        return self.context.paths.artifact(
            "drafts",
            f"film-{film_number:02d}",
            "revisions",
            scene_id,
            f"{revision_id}.json",
        )

    def _draft_scene_path(self, film_number: int, scene_id: str) -> Path:
        return self.context.paths.artifact(
            "drafts", f"film-{film_number:02d}", "scenes", f"{scene_id}.json"
        )

    def _history_initial_path(self, film_number: int, scene_id: str) -> Path:
        return self.context.paths.artifact(
            "drafts",
            f"film-{film_number:02d}",
            "revisions",
            scene_id,
            "initial.json",
        )

    def _pending_path(self, film_number: int, scene_id: str) -> Path:
        return self.context.paths.artifact(
            "drafts",
            f"film-{film_number:02d}",
            "revisions",
            scene_id,
            "pending.json",
        )


def revision_id(scene_id: str, version: int) -> str:
    return expected_revision_id(scene_id, version)
