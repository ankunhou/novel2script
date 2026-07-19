"""中文文本编码识别、章节切分和模型分块。"""

import hashlib
import re
from collections.abc import Sequence
from pathlib import Path

from novel2script.domain.source import SourceChapter, TextChunk
from novel2script.errors import Novel2ScriptError


def sha256_text(text: str) -> str:
    """以规范 UTF-8 表示计算内容哈希。"""

    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def read_chinese_text(path: Path) -> tuple[str, str]:
    """严格尝试常见中文编码，避免静默替换乱码。"""

    raw = path.read_bytes()
    encodings = _candidate_encodings(raw)
    for encoding in encodings:
        try:
            decoded = raw.decode(encoding, errors="strict")
        except UnicodeDecodeError:
            continue
        if _looks_readable(decoded):
            return normalize_text(decoded), encoding
    raise Novel2ScriptError(f"无法可靠识别文件编码：{path}。请先转换为 UTF-8、UTF-16 或 GB18030。")


def _candidate_encodings(raw: bytes) -> list[str]:
    if raw.startswith(b"\xef\xbb\xbf"):
        return ["utf-8-sig"]
    if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
        return ["utf-16"]
    sample = raw[:2_000]
    odd_nulls = sample[1::2].count(0)
    even_nulls = sample[::2].count(0)
    if max(odd_nulls, even_nulls) > max(4, len(sample) // 10):
        return ["utf-16-le", "utf-16-be", "utf-8", "gb18030", "big5"]
    return ["utf-8", "gb18030", "big5", "utf-16-le", "utf-16-be"]


def _looks_readable(text: str) -> bool:
    if not text:
        return False
    sample = text[:10_000]
    controls = sum(ord(char) < 32 and char not in "\n\r\t" for char in sample)
    return controls / len(sample) < 0.01


def normalize_text(text: str) -> str:
    """只规范换行和文件边界，不改变中文字符形态。"""

    normalized = text.replace("\r\n", "\n").replace("\r", "\n")
    return normalized.lstrip("\ufeff\x00").rstrip("\x00")


def split_chapters(text: str, pattern: str) -> list[SourceChapter]:
    """按标题行建立章节字符区间，保留标题前的有效前言。"""

    try:
        matches = list(re.finditer(pattern, text))
    except re.error as error:
        raise Novel2ScriptError(f"章节正则表达式无效：{error}") from error

    boundaries: list[tuple[int, str]] = []
    if not matches:
        boundaries.append((0, "全文"))
    else:
        if text[: matches[0].start()].strip():
            boundaries.append((0, "前言"))
        boundaries.extend((match.start(), match.group(0).strip()) for match in matches)

    chapters: list[SourceChapter] = []
    for index, (start, title) in enumerate(boundaries, start=1):
        end = boundaries[index][0] if index < len(boundaries) else len(text)
        chapter_text = text[start:end]
        chapters.append(
            SourceChapter(
                chapter_id=f"CH{index:04d}",
                ordinal=index,
                title=title or f"第 {index} 章",
                start=start,
                end=end,
                char_count=len(chapter_text),
                sha256=sha256_text(chapter_text),
            )
        )
    return chapters


def make_chunks(
    text: str,
    chapter: SourceChapter,
    max_chars: int,
    overlap: int,
) -> list[TextChunk]:
    """优先在段落边界切分超长章节，并保留少量重叠上下文。"""

    if overlap >= max_chars:
        raise Novel2ScriptError("chunk_overlap_chars 必须小于 chunk_chars。")
    chunks: list[TextChunk] = []
    cursor = chapter.start
    part = 1
    while cursor < chapter.end:
        proposed_end = min(cursor + max_chars, chapter.end)
        end = _find_natural_break(text, cursor, proposed_end, chapter.end)
        chunks.append(
            TextChunk(
                chunk_id=f"{chapter.chapter_id}-P{part:03d}",
                chapter_id=chapter.chapter_id,
                chapter_title=chapter.title,
                chapter_ids=[chapter.chapter_id],
                chapter_titles=[chapter.title],
                part=part,
                start=cursor,
                end=end,
                text=text[cursor:end].strip(),
            )
        )
        if end >= chapter.end:
            break
        cursor = max(cursor + 1, end - overlap)
        part += 1
    return chunks


def make_packed_chunks(
    text: str,
    chapters: Sequence[SourceChapter],
    max_chars: int,
    overlap: int,
) -> list[TextChunk]:
    """先切分超长章节，再把相邻短章节装入同一模型分块。"""

    pieces = [
        chunk for chapter in chapters for chunk in make_chunks(text, chapter, max_chars, overlap)
    ]
    groups: list[list[TextChunk]] = []
    current: list[TextChunk] = []
    current_size = 0
    for piece in pieces:
        separator_size = 2 if current else 0
        if current and current_size + separator_size + len(piece.text) > max_chars:
            groups.append(current)
            current = []
            current_size = 0
            separator_size = 0
        current.append(piece)
        current_size += separator_size + len(piece.text)
    if current:
        groups.append(current)
    return [_pack_group(group, index) for index, group in enumerate(groups, start=1)]


def _pack_group(group: list[TextChunk], index: int) -> TextChunk:
    chapter_ids = list(dict.fromkeys(item.chapter_id for item in group))
    chapter_titles = list(dict.fromkeys(item.chapter_title for item in group))
    first_id, last_id = chapter_ids[0], chapter_ids[-1]
    title = chapter_titles[0]
    if len(chapter_titles) > 1:
        title = f"{chapter_titles[0]} 至 {chapter_titles[-1]}"
    return TextChunk(
        chunk_id=f"PK{index:04d}-{first_id}-{last_id}",
        chapter_id=first_id if first_id == last_id else f"{first_id}..{last_id}",
        chapter_title=title,
        chapter_ids=chapter_ids,
        chapter_titles=chapter_titles,
        part=index,
        start=group[0].start,
        end=group[-1].end,
        text="\n\n".join(item.text for item in group),
    )


def _find_natural_break(text: str, start: int, proposed: int, limit: int) -> int:
    if proposed >= limit:
        return limit
    floor = start + int((proposed - start) * 0.65)
    paragraph = text.rfind("\n\n", floor, proposed)
    if paragraph >= floor:
        return paragraph + 2
    line = text.rfind("\n", floor, proposed)
    return line + 1 if line >= floor else proposed
