"""确定性篇幅估算与专业导出快照。"""

from datetime import UTC, datetime
from pathlib import Path
from xml.etree.ElementTree import fromstring

from pypdf import PdfReader

from novel2script.application.metrics import calculate_length
from novel2script.domain.adaptation import FilmOutline, FilmTreatment, SceneCard
from novel2script.domain.metrics import RuntimeEstimationProfile
from novel2script.domain.screenplay import FilmDraft, SceneDraft
from novel2script.exporters.fdx import render_fdx
from novel2script.exporters.fountain import render_fountain
from novel2script.exporters.pdf import render_pdf
from novel2script.exporters.pdf_validation import validate_rendered_pdf


def test_real_length_uses_body_not_model_estimate() -> None:
    draft, outline = _sample()
    report = calculate_length(draft, outline)

    assert report.calculated_minutes < report.model_estimated_minutes
    assert report.estimated_script_pages > 0
    assert {item.scope for item in report.findings} == {"scene", "sequence", "film"}
    assert report.scenes[0].dialogue_chars > 0
    assert report.scenes[0].action_chars > 0


def test_estimation_profile_is_configurable_and_recorded() -> None:
    draft, outline = _sample()
    profile = RuntimeEstimationProfile(action_chars_per_second=1.0, lines_per_page=40)

    customized = calculate_length(draft, outline, profile)
    default = calculate_length(draft, outline)

    assert customized.calculated_minutes > default.calculated_minutes
    assert customized.estimation_profile == profile
    assert customized.calculation_version == profile.calculation_version


def test_professional_exports_are_stable_and_valid(tmp_path) -> None:
    draft, _ = _sample()
    snapshot = (Path(__file__).parent / "snapshots" / "professional.fountain").read_text(
        encoding="utf-8"
    )
    assert render_fountain(draft, "星港余烬") == snapshot

    fdx = render_fdx(draft, "星港余烬")
    root = fromstring(fdx)
    paragraph_types = [item.attrib.get("Type") for item in root.findall("./Content/Paragraph")]
    assert root.tag == "FinalDraft"
    assert "Scene Heading" in paragraph_types
    assert "Dialogue" in paragraph_types

    pdf_path = tmp_path / "pdf" / "film-01.pdf"
    assert render_pdf(pdf_path, draft, "星港余烬") == 2
    assert pdf_path.read_bytes().startswith(b"%PDF")
    pdf_text = "\n".join(page.extract_text() for page in PdfReader(pdf_path).pages)
    assert "外景·山门·黎明" in pdf_text
    assert "�" not in pdf_text
    validation = validate_rendered_pdf(pdf_path, draft.title)
    assert validation.page_count == 2
    assert validation.embedded_fonts
    assert "第 1 页" in PdfReader(pdf_path).pages[1].extract_text()


def test_multi_page_pdf_has_continuous_body_page_numbers(tmp_path) -> None:
    draft, _ = _sample()
    scene = draft.scenes[0]
    draft.scenes = [
        scene.model_copy(
            update={
                "scene_id": f"F01-S{number:03d}",
                "heading": f"外景·山门·第{number}场",
            }
        )
        for number in range(1, 31)
    ]
    pdf_path = tmp_path / "multi-page.pdf"

    page_count = render_pdf(pdf_path, draft, "星港余烬")

    reader = PdfReader(pdf_path)
    assert page_count > 3
    for number, page in enumerate(reader.pages[1:], start=1):
        text = page.extract_text()
        assert draft.title in text
        assert f"第 {number} 页" in text


def _sample() -> tuple[FilmDraft, FilmOutline]:
    generated_at = datetime(2026, 7, 16, tzinfo=UTC)
    scene = SceneDraft.model_validate(
        {
            "scene_id": "F01-S001",
            "heading": "外景·山门·黎明",
            "summary": "沈砚作出选择。",
            "estimated_minutes": 8,
            "blocks": [
                {"kind": "action", "text": "警报灯掠过舷窗。沈砚握紧导航钥匙。"},
                {
                    "kind": "dialogue",
                    "character": "沈砚",
                    "parenthetical": "压低声音",
                    "text": "这一次，我自己选。",
                    "delivery": "on_screen",
                },
                {"kind": "narration", "speaker": "旁白", "text": "命运从不说明代价。"},
                {"kind": "montage", "title": "苦修", "beats": ["木剑落下。", "掌心结痂。"]},
                {"kind": "super", "text": "三年后"},
                {"kind": "transition", "text": "切至："},
            ],
        }
    )
    treatment = FilmTreatment(
        film_number=1,
        title="离港",
        logline="沈砚选择自己的航线。",
        theme="选择",
        genre="奇幻",
        tone="克制",
        target_runtime_minutes=100,
        protagonist_goal="改变命运",
        central_conflict="宗门规则",
        opening_image="星港",
        inciting_incident="航线关闭",
        midpoint="突破",
        climax="反抗",
        ending_image="飞船离开星港",
        synopsis="沈砚驾驶飞船离开星港。",
        sequences=[
            {
                "sequence_number": 1,
                "act": 1,
                "title": "选择",
                "target_minutes": 30,
                "objective": "取得通行许可",
                "conflict": "航线被封锁",
                "turn": "主动离开",
            },
            {
                "sequence_number": 2,
                "act": 2,
                "title": "追航",
                "target_minutes": 35,
                "objective": "变强",
                "conflict": "追杀",
                "turn": "突破",
            },
            {
                "sequence_number": 3,
                "act": 3,
                "title": "归来",
                "target_minutes": 35,
                "objective": "终结冲突",
                "conflict": "强敌",
                "turn": "获胜",
            },
        ],
    )
    card = SceneCard(
        scene_id="F01-S001",
        sequence_number=1,
        ordinal=1,
        heading=scene.heading,
        target_minutes=8,
        characters=["沈砚"],
        objective="离开",
        conflict="犹豫",
        turn="选择",
        entry_state="犹豫",
        exit_state="坚定",
    )
    draft = FilmDraft(film_number=1, title="离港", generated_at=generated_at, scenes=[scene])
    return draft, FilmOutline(treatment=treatment, scenes=[card])
