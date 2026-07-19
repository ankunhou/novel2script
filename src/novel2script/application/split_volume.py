"""从全集 TXT 中确定性拆出指定卷。"""

import re
from pathlib import Path

from novel2script.domain.volume import VolumeSplitResult
from novel2script.errors import Novel2ScriptError
from novel2script.infrastructure.json_store import atomic_write_text
from novel2script.infrastructure.text import read_chinese_text

DEFAULT_VOLUME_PATTERN = r"(?m)^[ \t]*(?:第[零〇一二三四五六七八九十百千万两\d]+卷)[^\n]{0,80}$"


class VolumeSplitService:
    """识别卷标题边界，完整保留目标卷正文。"""

    def run(
        self,
        source: Path,
        volume: int,
        output: Path | None = None,
        pattern: str = DEFAULT_VOLUME_PATTERN,
        force: bool = False,
    ) -> VolumeSplitResult:
        source = source.expanduser().resolve()
        if not source.is_file():
            raise Novel2ScriptError(f"全集文件不存在：{source}")
        text, encoding = read_chinese_text(source)
        try:
            matches = list(re.finditer(pattern, text))
        except re.error as error:
            raise Novel2ScriptError(f"卷标题正则无效：{error}") from error
        if not matches:
            raise Novel2ScriptError("没有识别到“第X卷”标题；可用 --pattern 指定格式。")
        selected_index = next(
            (
                index
                for index, match in enumerate(matches)
                if _extract_volume_number(match.group(0)) == volume
            ),
            None,
        )
        if selected_index is None:
            available = "、".join(match.group(0).strip() for match in matches[:20])
            raise Novel2ScriptError(f"没有找到第 {volume} 卷。已识别：{available}")
        match = matches[selected_index]
        end = (
            matches[selected_index + 1].start() if selected_index + 1 < len(matches) else len(text)
        )
        content = text[match.start() : end].strip() + "\n"
        title = match.group(0).strip()
        target = (output or source.with_name(f"{_safe_name(title)}.txt")).expanduser().resolve()
        if target.exists() and not force:
            raise Novel2ScriptError(f"输出文件已存在：{target}；如需覆盖请增加 --force。")
        atomic_write_text(target, content, newline="\n")
        return VolumeSplitResult(
            title=title,
            ordinal=volume,
            char_count=len(content),
            detected_encoding=encoding,
            output_path=target,
        )


def _extract_volume_number(title: str) -> int:
    match = re.search(r"第([零〇一二三四五六七八九十百千万两\d]+)卷", title)
    if match is None:
        return 0
    value = match.group(1)
    return int(value) if value.isdigit() else _chinese_number(value)


def _chinese_number(value: str) -> int:
    digits = {
        "零": 0,
        "〇": 0,
        "一": 1,
        "二": 2,
        "两": 2,
        "三": 3,
        "四": 4,
        "五": 5,
        "六": 6,
        "七": 7,
        "八": 8,
        "九": 9,
    }
    units = {"十": 10, "百": 100, "千": 1_000, "万": 10_000}
    total = 0
    section = 0
    number = 0
    for character in value:
        if character in digits:
            number = digits[character]
        elif character == "万":
            section = (section + number) * units[character]
            total += section
            section = 0
            number = 0
        elif character in units:
            unit = units[character]
            section += (number or 1) * unit
            number = 0
    return total + section + number


def _safe_name(value: str) -> str:
    return re.sub(r'[<>:"/\\|?*]', "_", value).strip(" .")
