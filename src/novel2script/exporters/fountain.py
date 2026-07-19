"""Fountain 纯文本剧本渲染。"""

from novel2script.domain.screenplay import (
    ActionBlock,
    DialogueBlock,
    FilmDraft,
    IntercutBlock,
    MontageBlock,
    NarrationBlock,
    SpecialBlock,
    SuperBlock,
    TransitionBlock,
)


def render_fountain(draft: FilmDraft, source_title: str) -> str:
    """用强制标记保证中文场景标题和人物名被 Fountain 正确识别。"""

    lines = [
        f"Title: {draft.title}",
        "Credit: 电影改编剧本",
        f"Source: {source_title}",
        f"Draft date: {draft.generated_at.date().isoformat()}",
        "",
        "",
    ]
    for scene in draft.scenes:
        lines.extend([f".{scene.heading}", ""])
        for block in scene.blocks:
            if isinstance(block, ActionBlock):
                lines.extend([block.text, ""])
            elif isinstance(block, DialogueBlock):
                modifier = {"voice_over": " (V.O.)", "off_screen": " (O.S.)"}.get(
                    block.delivery, ""
                )
                dual = " ^" if block.dual else ""
                lines.append(f"@{block.character}{modifier}{dual}")
                if block.parenthetical:
                    lines.append(f"（{block.parenthetical}）")
                lines.extend([block.text, ""])
            elif isinstance(block, NarrationBlock):
                lines.extend([f"@{block.speaker} (V.O.)", block.text, ""])
            elif isinstance(block, MontageBlock):
                lines.extend([f".蒙太奇 - {block.title}", ""])
                lines.extend(f"- {beat}" for beat in block.beats)
                lines.append("")
            elif isinstance(block, IntercutBlock):
                lines.extend([f"交叉剪辑 - {' / '.join(block.locations)}", ""])
                lines.extend(f"- {beat}" for beat in block.beats)
                lines.append("")
            elif isinstance(block, SuperBlock):
                lines.extend([f">字幕：{block.text}<", ""])
            elif isinstance(block, SpecialBlock):
                lines.extend([f"[[{block.label}]]", block.text, ""])
            elif isinstance(block, TransitionBlock):
                lines.extend([f">{block.text}", ""])
        lines.append("")
    return "\n".join(lines).rstrip() + "\n"
