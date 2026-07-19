"""按卷拆分结果。"""

from pathlib import Path

from pydantic import Field

from novel2script.domain.base import DomainModel


class VolumeSplitResult(DomainModel):
    title: str
    ordinal: int = Field(ge=1)
    char_count: int = Field(ge=1)
    detected_encoding: str
    output_path: Path
