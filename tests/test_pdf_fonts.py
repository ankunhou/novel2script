"""跨平台中文字体选择必须可诊断且只接受嵌入字体。"""

from pathlib import Path

import pytest

from novel2script.errors import Novel2ScriptError
from novel2script.exporters.pdf_fonts import FONT_ENV, register_cjk_font


def test_missing_configured_font_is_rejected(monkeypatch, tmp_path) -> None:
    missing = tmp_path / "不存在.ttf"
    monkeypatch.setenv(FONT_ENV, str(missing))

    with pytest.raises(Novel2ScriptError, match="字体不存在"):
        register_cjk_font()


def test_configured_non_cjk_font_is_rejected(monkeypatch) -> None:
    candidate = next(
        (
            path
            for path in (
                Path("C:/Windows/Fonts/arial.ttf"),
                Path("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"),
            )
            if path.is_file()
        ),
        None,
    )
    if candidate is None:
        pytest.skip("当前环境没有可用的非中文测试字体")
    monkeypatch.setenv(FONT_ENV, str(candidate))

    with pytest.raises(Novel2ScriptError, match="缺少中文字形"):
        register_cjk_font()
