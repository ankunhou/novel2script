"""便于人工阅读和批注的 Markdown 渲染。"""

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


def render_markdown(draft: FilmDraft, source_title: str) -> str:
    """渲染带场景 ID 的中文阅读版。"""

    lines = [
        f"# {draft.title}",
        "",
        f"> 原著项目：{source_title}",
        f"> 生成日期：{draft.generated_at.date().isoformat()}",
        "",
    ]
    for scene in draft.scenes:
        lines.extend([f"## {scene.scene_id}　{scene.heading}", ""])
        for block in scene.blocks:
            if isinstance(block, ActionBlock):
                lines.extend([block.text, ""])
            elif isinstance(block, DialogueBlock):
                parenthetical = f"（{block.parenthetical}）" if block.parenthetical else ""
                delivery = {
                    "voice_over": "（画外音）",
                    "off_screen": "（离屏）",
                }.get(block.delivery, "")
                dual = "（双人对白）" if block.dual else ""
                lines.extend(
                    [f"**{block.character}**{delivery}{dual}{parenthetical}", "", block.text, ""]
                )
            elif isinstance(block, NarrationBlock):
                lines.extend([f"**{block.speaker}（旁白）**", "", block.text, ""])
            elif isinstance(block, MontageBlock):
                lines.extend([f"### 蒙太奇：{block.title}", ""])
                lines.extend(f"- {beat}" for beat in block.beats)
                lines.append("")
            elif isinstance(block, IntercutBlock):
                lines.extend([f"### 交叉剪辑：{' / '.join(block.locations)}", ""])
                lines.extend(f"- {beat}" for beat in block.beats)
                lines.append("")
            elif isinstance(block, SuperBlock):
                lines.extend([f"> **字幕：**{block.text}", ""])
            elif isinstance(block, SpecialBlock):
                lines.extend([f"### {block.label}", "", block.text, ""])
            elif isinstance(block, TransitionBlock):
                lines.extend([f"*{block.text}*", ""])
    return "\n".join(lines).rstrip() + "\n"
