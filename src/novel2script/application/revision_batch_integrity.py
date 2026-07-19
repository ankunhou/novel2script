"""修订批次日志和不可变场景记录的完整性校验。"""

from novel2script.domain.revision import (
    RevisionBatchCommit,
    RevisionBatchEntry,
    SceneRevisionRecord,
)
from novel2script.domain.screenplay import SceneDraft
from novel2script.errors import Novel2ScriptError
from novel2script.infrastructure.cache import fingerprint

REVISION_BATCH_VERSION = "revision-batch-v2-verified"


def revision_batch_id(batch: RevisionBatchCommit) -> str:
    """只用批次不可变输入生成稳定 ID。"""

    return fingerprint(
        REVISION_BATCH_VERSION,
        batch.schema_version,
        batch.film_number,
        batch.base_draft_fingerprint,
        batch.result_draft_fingerprint,
        batch.report_fingerprint,
        batch.ledger_epoch,
        batch.ledger_draft_fingerprint,
        batch.ledger_fingerprint,
        batch.entries,
    )[:24]


def validate_batch_integrity(batch: RevisionBatchCommit) -> None:
    """恢复前拒绝正文或身份与日志声明不一致的批次。"""

    if batch.schema_version != 2:
        raise Novel2ScriptError("待恢复修订批次版本过旧，不能自动提交。")
    if fingerprint(batch.draft) != batch.result_draft_fingerprint:
        raise Novel2ScriptError("待恢复修订批次的完整草稿指纹不一致。")
    if revision_batch_id(batch) != batch.batch_id:
        raise Novel2ScriptError("待恢复修订批次的批次 ID 校验失败。")


def validate_entry_integrity(
    entry: RevisionBatchEntry,
    record: SceneRevisionRecord,
    result_scene: SceneDraft | None,
) -> None:
    """问题声明必须能由不可变记录和本次目标集合唯一重算。"""

    targets = sorted(set(entry.target_issue_ids))
    expected_resolved = sorted(set(record.resolved_issue_ids) & set(targets))
    valid = (
        entry.scene_id == record.scene_id
        and entry.revision_id == record.revision_id
        and entry.target_issue_ids == targets
        and set(targets).issubset(record.input_issue_ids)
        and entry.resolved_issue_ids == expected_resolved
        and fingerprint(record.scene) == entry.scene_fingerprint
        and result_scene is not None
        and fingerprint(result_scene) == entry.scene_fingerprint
    )
    if not valid:
        raise Novel2ScriptError(f"{entry.scene_id} 的修订记录或问题声明完整性校验失败。")
