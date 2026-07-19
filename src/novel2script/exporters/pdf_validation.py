"""对最终 PDF 的字体嵌入、中文文本和分页进行确定性验收。"""

from dataclasses import dataclass
from pathlib import Path
from typing import Any

from pypdf import PdfReader

from novel2script.errors import Novel2ScriptError


@dataclass(frozen=True, slots=True)
class PdfValidationResult:
    page_count: int
    embedded_fonts: tuple[str, ...]


def validate_rendered_pdf(path: Path, expected_title: str) -> PdfValidationResult:
    """拒绝未嵌入字体、中文乱码或正文页码缺失的 PDF。"""

    reader = PdfReader(str(path))
    if len(reader.pages) < 2:
        raise Novel2ScriptError("PDF 缺少标题页或剧本正文页。")
    page_texts = [(page.extract_text() or "") for page in reader.pages]
    combined = "\n".join(page_texts)
    if expected_title not in page_texts[0]:
        raise Novel2ScriptError("PDF 标题页缺少剧本标题。")
    if "�" in combined or "\x00" in combined:
        raise Novel2ScriptError("PDF 中文文本包含替换字符或空字节。")
    for number, text in enumerate(page_texts[1:], start=1):
        marker = f"第 {number} 页"
        if expected_title not in text or marker not in text:
            raise Novel2ScriptError(f"PDF 正文第 {number} 页缺少页眉或页码。")
    embedded = _embedded_font_names(reader)
    if not embedded:
        raise Novel2ScriptError("PDF 没有嵌入字体，跨平台阅读可能出现中文乱码。")
    return PdfValidationResult(page_count=len(reader.pages), embedded_fonts=tuple(sorted(embedded)))


def _embedded_font_names(reader: PdfReader) -> set[str]:
    names: set[str] = set()
    for page in reader.pages:
        resources = _object(page.get("/Resources"))
        fonts = _object(resources.get("/Font", {})) if isinstance(resources, dict) else {}
        if not isinstance(fonts, dict):
            continue
        for reference in fonts.values():
            font = _object(reference)
            if not isinstance(font, dict):
                continue
            if _font_is_embedded(font):
                names.add(str(font.get("/BaseFont", "unknown")))
    return names


def _font_is_embedded(font: dict[str, Any]) -> bool:
    descriptors: list[Any] = [font.get("/FontDescriptor")]
    descendants = _object(font.get("/DescendantFonts", []))
    if isinstance(descendants, list):
        descriptors.extend(
            _object(descendant).get("/FontDescriptor")
            for descendant in descendants
            if isinstance(_object(descendant), dict)
        )
    for descriptor in descriptors:
        value = _object(descriptor)
        if isinstance(value, dict) and any(
            key in value for key in ("/FontFile", "/FontFile2", "/FontFile3")
        ):
            return True
    return False


def _object(value: Any) -> Any:
    return value.get_object() if hasattr(value, "get_object") else value
