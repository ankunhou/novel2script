"""安全废弃尚未写入聚合草稿的修订批次。"""

from datetime import UTC, datetime

from novel2script.application.revision_batch_integrity import validate_entry_integrity
from novel2script.application.revision_diff import scene_diff
from novel2script.application.revision_recovery import expected_revision_id
from novel2script.application.revision_store import RevisionStore
from novel2script.domain.revision import RevisionBatchCommit, SceneRevisionRecord
from novel2script.domain.screenplay import FilmDraft
from novel2script.errors import Novel2ScriptError
from novel2script.infrastructure.cache import fingerprint
from novel2script.infrastructure.json_store import read_model
from novel2script.infrastructure.project import ProjectContext


def restore_base_histories(
    context: ProjectContext,
    store: RevisionStore,
    batch: RevisionBatchCommit,
) -> None:
    """用可重放回滚把未提交记录接回当前聚合基线。"""

    draft_path = context.paths.artifact("drafts", f"film-{batch.film_number:02d}.json")
    current_draft = read_model(draft_path, FilmDraft)
    if fingerprint(current_draft) != batch.base_draft_fingerprint:
        raise Novel2ScriptError("废弃修订批次时聚合草稿已偏离原基线。")
    result_scenes = {scene.scene_id: scene for scene in batch.draft.scenes}
    for entry in batch.entries:
        history = store.recover_history(batch.film_number, entry.scene_id)
        if entry.revision_id not in history.revisions:
            raise Novel2ScriptError(f"{entry.scene_id} 的废弃批次修订记录缺失。")
        record = store.read_record(history, entry.revision_id)
        validate_entry_integrity(entry, record, result_scenes.get(entry.scene_id))
        base_scene = store.scene_at(batch.film_number, entry.scene_id, record.version - 1)
        if fingerprint(base_scene) != record.input_scene_fingerprint:
            raise Novel2ScriptError(f"{entry.scene_id} 的修订输入无法还原到聚合基线。")
        latest = store.latest_scene(history)
        if latest == base_scene:
            continue
        if latest is None or history.latest_revision_id != entry.revision_id:
            raise Novel2ScriptError(f"{entry.scene_id} 的版本链已偏离待废弃批次。")
        version = len(history.revisions) + 1
        rollback = SceneRevisionRecord(
            revision_id=expected_revision_id(entry.scene_id, version),
            film_number=batch.film_number,
            scene_id=entry.scene_id,
            version=version,
            created_at=datetime.now(UTC),
            action="rollback",
            input_scene_fingerprint=fingerprint(latest),
            parent_revision_id=history.latest_revision_id,
            restored_from_revision_id=record.parent_revision_id or "initial",
            change_summary=f"废弃未提交批次 {batch.batch_id}，恢复聚合草稿基线",
            unified_diff=scene_diff(latest, base_scene, version - 1, version),
            scene=base_scene.model_copy(deep=True),
        )
        store.append(history, rollback)
