"""Final Draft XML（FDX）剧本导出。"""

from xml.etree.ElementTree import Element, SubElement, indent, tostring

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


def render_fdx(draft: FilmDraft, source_title: str) -> str:
    """生成可由 Final Draft 等编剧软件导入的 UTF-8 FDX。"""

    root = Element(
        "FinalDraft",
        {"DocumentType": "Script", "Template": "No", "Version": "1"},
    )
    content = SubElement(root, "Content")
    for index, scene in enumerate(draft.scenes, start=1):
        _paragraph(content, "Scene Heading", scene.heading, Number=str(index))
        for block in scene.blocks:
            if isinstance(block, ActionBlock):
                _paragraph(content, "Action", block.text)
            elif isinstance(block, DialogueBlock):
                modifier = {"voice_over": " (V.O.)", "off_screen": " (O.S.)"}.get(
                    block.delivery, ""
                )
                _paragraph(content, "Character", f"{block.character}{modifier}")
                if block.parenthetical:
                    _paragraph(content, "Parenthetical", f"（{block.parenthetical}）")
                attributes = {"DualDialogue": "Yes"} if block.dual else {}
                _paragraph(content, "Dialogue", block.text, **attributes)
            elif isinstance(block, NarrationBlock):
                _paragraph(content, "Character", f"{block.speaker} (V.O.)")
                _paragraph(content, "Dialogue", block.text)
            elif isinstance(block, MontageBlock):
                _paragraph(content, "Action", f"蒙太奇 - {block.title}")
                for beat in block.beats:
                    _paragraph(content, "Action", f"• {beat}")
            elif isinstance(block, IntercutBlock):
                _paragraph(content, "Action", f"交叉剪辑 - {' / '.join(block.locations)}")
                for beat in block.beats:
                    _paragraph(content, "Action", f"• {beat}")
            elif isinstance(block, SuperBlock):
                _paragraph(content, "Action", f"字幕：{block.text}")
            elif isinstance(block, SpecialBlock):
                _paragraph(content, "Action", f"{block.label}：{block.text}")
            elif isinstance(block, TransitionBlock):
                _paragraph(content, "Transition", block.text)

    title_page = SubElement(root, "TitlePage")
    title_content = SubElement(title_page, "Content")
    _paragraph(title_content, "Title", draft.title)
    _paragraph(title_content, "Credit", "电影改编剧本")
    _paragraph(title_content, "Source", f"原著项目：{source_title}")
    _paragraph(
        title_content,
        "Draft date",
        f"修订日期：{draft.generated_at.date().isoformat()}",
    )
    indent(root, space="  ")
    xml = tostring(root, encoding="unicode", short_empty_elements=True)
    return f'<?xml version="1.0" encoding="UTF-8"?>\n{xml}\n'


def _paragraph(parent: Element, paragraph_type: str, text: str, **attributes: str) -> None:
    paragraph = SubElement(parent, "Paragraph", {"Type": paragraph_type, **attributes})
    SubElement(paragraph, "Text").text = text
