"""按卷拆分与长篇小说本地处理回归。"""

from novel2script.application.split_volume import VolumeSplitService
from novel2script.infrastructure.text import make_packed_chunks, split_chapters


def test_split_volume_keeps_exact_boundaries_and_utf8(tmp_path) -> None:
    source = tmp_path / "全集.txt"
    source.write_text(
        "序言\n说明\n第六卷 前尘\n第601章 风起\n六卷正文\n"
        "第七卷 星门\n第701章 启航\n七卷正文\n第八卷 远航\n第801章 新篇\n",
        encoding="utf-8",
    )
    target = tmp_path / "第七卷.txt"

    result = VolumeSplitService().run(source, 7, target)
    content = target.read_text(encoding="utf-8")

    assert result.title == "第七卷 星门"
    assert content.startswith("第七卷 星门")
    assert "七卷正文" in content
    assert "第八卷" not in content


def test_generated_long_novel_has_no_oversized_packed_chunks() -> None:
    text = "\n".join(
        f"第{number}章 事件{number}\n" + "调查员沿着航迹追查线索。" * 400
        for number in range(1, 121)
    )
    pattern = r"(?m)^第\d+章[^\n]*$"
    chapters = split_chapters(text, pattern)
    chunks = make_packed_chunks(text, chapters, max_chars=16_000, overlap=500)

    assert len(chapters) == 120
    assert len(chunks) >= 40
    assert max(len(chunk.text) for chunk in chunks) <= 16_000
    assert chunks[0].start == 0
    assert chunks[-1].end == len(text)
