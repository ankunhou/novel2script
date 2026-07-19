"""跨平台发现并注册可嵌入的中文字体。"""

import hashlib
import os
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path

from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont

from novel2script.errors import Novel2ScriptError

FONT_ENV = "N2S_PDF_FONT"
COMMON_FONT_PATHS = (
    Path("C:/Windows/Fonts/msyh.ttc"),
    Path("C:/Windows/Fonts/simsun.ttc"),
    Path("/System/Library/Fonts/PingFang.ttc"),
    Path("/Library/Fonts/Arial Unicode.ttf"),
    Path("/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc"),
    Path("/usr/share/fonts/opentype/noto/NotoSerifCJK-Regular.ttc"),
    Path("/usr/share/fonts/truetype/noto/NotoSansCJK-Regular.ttc"),
    Path("/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc"),
)
_REQUIRED_GLYPHS = "中文剧本·（）"


@dataclass(frozen=True, slots=True)
class RegisteredCjkFont:
    """已验证可用并注册到 ReportLab 的中文字体。"""

    name: str
    path: Path


def register_cjk_font() -> RegisteredCjkFont:
    """注册首个覆盖常用中文标点的字体；失败时给出可执行修复方式。"""

    configured = os.getenv(FONT_ENV, "").strip()
    if configured:
        path = Path(configured).expanduser()
        if not path.is_file():
            raise Novel2ScriptError(f"{FONT_ENV} 指向的字体不存在：{path}")
        try:
            return _register(path)
        except Exception as error:
            raise Novel2ScriptError(
                f"{FONT_ENV} 指向的字体无法嵌入或缺少中文字形：{path}（{error}）"
            ) from error

    errors: list[str] = []
    for path in _candidate_paths():
        try:
            return _register(path)
        except Exception as error:
            errors.append(f"{path}: {error}")
    detail = f"；已尝试 {len(errors)} 个候选" if errors else ""
    raise Novel2ScriptError(
        f"未找到可嵌入的中文字体{detail}。请设置 {FONT_ENV}；Ubuntu/Debian 可安装 fonts-wqy-zenhei。"
    )


def _candidate_paths() -> list[Path]:
    candidates = [path for path in COMMON_FONT_PATHS if path.is_file()]
    candidates.extend(_fontconfig_paths())
    unique: list[Path] = []
    seen: set[str] = set()
    for path in candidates:
        key = str(path.resolve()).casefold()
        if key not in seen and path.is_file():
            seen.add(key)
            unique.append(path)
    return unique


def _fontconfig_paths() -> list[Path]:
    """在常见固定路径之外，使用 Linux fontconfig 查找支持中文的字体。"""

    executable = shutil.which("fc-list")
    if executable is None:
        return []
    try:
        result = subprocess.run(
            [executable, ":lang=zh", "-f", "%{file}\n"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=5,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return []
    if result.returncode != 0:
        return []
    return [Path(line.strip()) for line in result.stdout.splitlines() if line.strip()]


def _register(path: Path) -> RegisteredCjkFont:
    digest = hashlib.sha256(str(path.resolve()).encode("utf-8")).hexdigest()[:12]
    name = f"Novel2Script-CJK-{digest}"
    if name not in pdfmetrics.getRegisteredFontNames():
        pdfmetrics.registerFont(TTFont(name, str(path), subfontIndex=0))
    font = pdfmetrics.getFont(name)
    char_to_glyph = getattr(font.face, "charToGlyph", {})
    missing = [character for character in _REQUIRED_GLYPHS if ord(character) not in char_to_glyph]
    if missing:
        raise ValueError(f"缺少字形：{''.join(missing)}")
    return RegisteredCjkFont(name=name, path=path)
