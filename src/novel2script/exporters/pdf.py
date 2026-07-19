"""带中文字体、标题页、场号和页码的剧本 PDF。"""

from pathlib import Path
from xml.sax.saxutils import escape

from reportlab.lib.enums import TA_CENTER, TA_LEFT, TA_RIGHT
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.pdfgen.canvas import Canvas
from reportlab.platypus import (
    BaseDocTemplate,
    KeepTogether,
    PageBreak,
    Paragraph,
    SimpleDocTemplate,
    Spacer,
)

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
from novel2script.exporters.pdf_fonts import register_cjk_font
from novel2script.exporters.pdf_validation import validate_rendered_pdf


def render_pdf(path: Path, draft: FilmDraft, source_title: str) -> int:
    """写入中文剧本 PDF，返回包括标题页在内的实际页数。"""

    font_name = register_cjk_font().name
    path.parent.mkdir(parents=True, exist_ok=True)
    document = SimpleDocTemplate(
        str(path),
        pagesize=A4,
        leftMargin=26 * mm,
        rightMargin=20 * mm,
        topMargin=22 * mm,
        bottomMargin=20 * mm,
        title=draft.title,
        author="Novel2Script",
        subject=f"改编自 {source_title}",
        creator="Novel2Script",
    )
    styles = _styles(font_name)
    story = _title_page(draft, source_title, styles)
    story.extend(_script_body(draft, styles))
    revision_date = draft.generated_at.date().isoformat()

    def later_page(canvas: Canvas, doc: BaseDocTemplate) -> None:
        canvas.saveState()
        canvas.setFont(font_name, 8.5)
        canvas.drawString(26 * mm, A4[1] - 12 * mm, draft.title)
        canvas.drawRightString(A4[0] - 20 * mm, A4[1] - 12 * mm, f"修订：{revision_date}")
        canvas.drawRightString(A4[0] - 20 * mm, 10 * mm, f"第 {max(1, doc.page - 1)} 页")
        canvas.restoreState()

    document.build(story, onFirstPage=lambda canvas, doc: None, onLaterPages=later_page)
    return validate_rendered_pdf(path, draft.title).page_count


def _styles(font_name: str) -> dict[str, ParagraphStyle]:
    common = {"fontName": font_name, "wordWrap": "CJK", "textColor": "#111111"}
    return {
        "title": ParagraphStyle("TitleCN", fontSize=24, leading=34, alignment=TA_CENTER, **common),
        "center": ParagraphStyle(
            "CenterCN", fontSize=11, leading=18, alignment=TA_CENTER, **common
        ),
        "heading": ParagraphStyle(
            "HeadingCN",
            fontSize=11,
            leading=16,
            spaceBefore=9,
            spaceAfter=6,
            keepWithNext=True,
            **common,
        ),
        "action": ParagraphStyle(
            "ActionCN", fontSize=10.5, leading=16, spaceAfter=7, alignment=TA_LEFT, **common
        ),
        "character": ParagraphStyle(
            "CharacterCN",
            fontSize=10.5,
            leading=14,
            leftIndent=58 * mm,
            spaceBefore=3,
            **common,
        ),
        "parenthetical": ParagraphStyle(
            "ParentheticalCN",
            fontSize=9.5,
            leading=13,
            leftIndent=45 * mm,
            rightIndent=35 * mm,
            **common,
        ),
        "dialogue": ParagraphStyle(
            "DialogueCN",
            fontSize=10.5,
            leading=15,
            leftIndent=36 * mm,
            rightIndent=30 * mm,
            spaceAfter=5,
            **common,
        ),
        "transition": ParagraphStyle(
            "TransitionCN", fontSize=10, leading=15, alignment=TA_RIGHT, spaceAfter=7, **common
        ),
        "label": ParagraphStyle(
            "LabelCN", fontSize=10.5, leading=16, alignment=TA_CENTER, spaceAfter=5, **common
        ),
    }


def _title_page(
    draft: FilmDraft,
    source_title: str,
    styles: dict[str, ParagraphStyle],
) -> list:
    return [
        Spacer(1, 62 * mm),
        Paragraph(escape(draft.title), styles["title"]),
        Spacer(1, 9 * mm),
        Paragraph("电影改编剧本", styles["center"]),
        Spacer(1, 58 * mm),
        Paragraph(f"原著项目：{escape(source_title)}", styles["center"]),
        Paragraph(
            f"修订日期：{draft.generated_at.date().isoformat()}",
            styles["center"],
        ),
        PageBreak(),
    ]


def _script_body(draft: FilmDraft, styles: dict[str, ParagraphStyle]) -> list:
    story: list = []
    for scene_number, scene in enumerate(draft.scenes, start=1):
        story.append(
            Paragraph(
                f"{scene_number}.　{escape(scene.heading)}",
                styles["heading"],
            )
        )
        for block in scene.blocks:
            if isinstance(block, ActionBlock):
                story.append(Paragraph(_paragraph_text(block.text), styles["action"]))
            elif isinstance(block, DialogueBlock):
                story.append(_dialogue_group(block, styles))
            elif isinstance(block, NarrationBlock):
                story.append(_narration_group(block, styles))
            elif isinstance(block, MontageBlock):
                story.append(Paragraph(f"蒙太奇　{escape(block.title)}", styles["label"]))
                story.extend(
                    Paragraph(f"- {escape(beat)}", styles["action"]) for beat in block.beats
                )
            elif isinstance(block, IntercutBlock):
                locations = " / ".join(escape(item) for item in block.locations)
                story.append(Paragraph(f"交叉剪辑　{locations}", styles["label"]))
                story.extend(
                    Paragraph(f"- {escape(beat)}", styles["action"]) for beat in block.beats
                )
            elif isinstance(block, SuperBlock):
                story.append(Paragraph(f"字幕：{escape(block.text)}", styles["label"]))
            elif isinstance(block, SpecialBlock):
                story.extend(
                    [
                        Paragraph(escape(block.label), styles["label"]),
                        Paragraph(_paragraph_text(block.text), styles["action"]),
                    ]
                )
            elif isinstance(block, TransitionBlock):
                story.append(Paragraph(escape(block.text), styles["transition"]))
    return story


def _dialogue_group(block: DialogueBlock, styles: dict[str, ParagraphStyle]) -> KeepTogether:
    modifier = {"voice_over": "（画外音）", "off_screen": "（离屏）"}.get(block.delivery, "")
    dual = "（双人对白）" if block.dual else ""
    items = [Paragraph(f"{escape(block.character)}{modifier}{dual}", styles["character"])]
    if block.parenthetical:
        items.append(Paragraph(f"（{escape(block.parenthetical)}）", styles["parenthetical"]))
    items.append(Paragraph(_paragraph_text(block.text), styles["dialogue"]))
    return KeepTogether(items)


def _narration_group(block: NarrationBlock, styles: dict[str, ParagraphStyle]) -> KeepTogether:
    return KeepTogether(
        [
            Paragraph(f"{escape(block.speaker)}（旁白）", styles["character"]),
            Paragraph(_paragraph_text(block.text), styles["dialogue"]),
        ]
    )


def _paragraph_text(text: str) -> str:
    return escape(text).replace("\n", "<br/>")
