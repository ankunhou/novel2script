"""把模型生成的原著引用限制在已批准场景卡的证据集合内。"""

from novel2script.domain.screenplay import (
    ActionBlock,
    DialogueBlock,
    IntercutBlock,
    MontageBlock,
    NarrationBlock,
    SceneDraft,
)
from novel2script.domain.story import SourceReference


def enforce_scene_source_refs(
    scene: SceneDraft,
    allowed_refs: list[SourceReference],
) -> None:
    """固定场景根引用，过滤所有正文块的未知引用。"""

    allowed_ids = {ref.chunk_id for ref in allowed_refs}
    scene.source_refs = list(allowed_refs)
    for block in scene.blocks:
        if not isinstance(
            block,
            (ActionBlock, DialogueBlock, NarrationBlock, MontageBlock, IntercutBlock),
        ):
            continue
        block.source_refs = [ref for ref in block.source_refs if ref.chunk_id in allowed_ids]
        if isinstance(block, ActionBlock) and not block.source_refs:
            block.source_refs = list(allowed_refs)
