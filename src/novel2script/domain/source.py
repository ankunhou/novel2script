"""原著、章节和文本分块模型。"""

from datetime import datetime

from pydantic import Field

from novel2script.domain.base import DomainModel


class SourceChapter(DomainModel):
    """规范化原文中的一个章节区间，偏移量按 Python 字符计数。"""

    chapter_id: str = Field(pattern=r"^CH\d{4}$")
    ordinal: int = Field(ge=1)
    title: str
    start: int = Field(ge=0)
    end: int = Field(gt=0)
    char_count: int = Field(ge=0)
    sha256: str = Field(min_length=64, max_length=64)


class SourceManifest(DomainModel):
    """导入后原著的只读索引。"""

    source_name: str
    source_path: str
    normalized_path: str
    detected_encoding: str
    sha256: str = Field(min_length=64, max_length=64)
    total_chars: int = Field(gt=0)
    imported_at: datetime
    chapters: list[SourceChapter] = Field(min_length=1)


class TextChunk(DomainModel):
    """提供给模型的一段原著文本，不作为长期领域产物。"""

    chunk_id: str = Field(pattern=r"^(?:CH\d{4}-P\d{3}|PK\d{4,}-CH\d{4}-CH\d{4})$")
    chapter_id: str
    chapter_title: str
    chapter_ids: list[str] = Field(min_length=1)
    chapter_titles: list[str] = Field(min_length=1)
    part: int = Field(ge=1)
    start: int = Field(ge=0)
    end: int = Field(gt=0)
    text: str = Field(min_length=1)
