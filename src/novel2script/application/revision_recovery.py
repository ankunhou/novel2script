"""单场不可变修订接回历史索引前的纯校验。"""

from novel2script.domain.revision import SceneRevisionHistory, SceneRevisionRecord
from novel2script.domain.screenplay import SceneDraft
from novel2script.errors import Novel2ScriptError
from novel2script.infrastructure.cache import fingerprint


def expected_revision_id(scene_id: str, version: int) -> str:
    """生成场景递增版本 ID。"""

    return f"{scene_id}-R{version:03d}"


def validate_recovery(
    history: SceneRevisionHistory,
    record: SceneRevisionRecord,
    current: SceneDraft,
) -> None:
    """只允许电影、场景、父版本和输入正文完全匹配的下一版本。"""

    if record.film_number != history.film_number or record.scene_id != history.scene_id:
        raise Novel2ScriptError("待恢复修订与场景历史不匹配。")
    expected_version = len(history.revisions) + 1
    if record.version != expected_version or record.revision_id != expected_revision_id(
        history.scene_id, expected_version
    ):
        raise Novel2ScriptError(f"{record.scene_id} 的待恢复修订版本不连续。")
    if record.parent_revision_id != history.latest_revision_id:
        raise Novel2ScriptError(f"{record.scene_id} 的待恢复修订父版本已经变化。")
    if record.input_scene_fingerprint and record.input_scene_fingerprint != fingerprint(current):
        raise Novel2ScriptError(f"{record.scene_id} 的待恢复修订输入场景已经变化。")


def interrupted_recovery(
    record: SceneRevisionRecord,
    input_scene: SceneDraft,
    current_issue_ids: set[str],
    input_context_fingerprint: str,
) -> SceneRevisionRecord | None:
    """只恢复输入上下文未过期且覆盖当前问题集合的最新修订。"""

    if (
        record.action != "revise"
        or record.input_context_fingerprint != input_context_fingerprint
        or record.input_scene_fingerprint != fingerprint(input_scene)
        or not current_issue_ids.issubset(record.input_issue_ids)
    ):
        return None
    return record
