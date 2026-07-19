"""中文文本基础设施测试。"""

from novel2script.infrastructure.text import (
    make_packed_chunks,
    read_chinese_text,
    split_chapters,
)


def test_read_gb18030_and_split_chapters(tmp_path) -> None:
    source = tmp_path / "中文小说.txt"
    source.write_bytes("第一章 出发\n林舟离开。\n第二章 归来\n林舟回来。".encode("gb18030"))

    text, encoding = read_chinese_text(source)
    chapters = split_chapters(
        text,
        r"(?m)^第[零一二三四五六七八九十百千万两\d]+章[^\n]{0,80}$",
    )

    assert encoding == "gb18030"
    assert [chapter.title for chapter in chapters] == ["第一章 出发", "第二章 归来"]
    assert text[chapters[1].start : chapters[1].end].startswith("第二章")


def test_pack_adjacent_short_chapters_without_losing_boundaries() -> None:
    text = """第一章 出发
甲乙丙丁戊。
第二章 山路
己庚辛壬癸。
第三章 归来
子丑寅卯辰。
"""
    chapters = split_chapters(
        text,
        r"(?m)^第[零一二三四五六七八九十百千万两\d]+章[^\n]{0,80}$",
    )

    chunks = make_packed_chunks(text, chapters, max_chars=40, overlap=0)

    assert len(chunks) < len(chapters)
    assert all(len(chunk.text) <= 40 for chunk in chunks)
    assert chunks[0].chapter_ids == ["CH0001", "CH0002"]
    assert chunks[0].chunk_id == "PK0001-CH0001-CH0002"
    assert "第一章 出发" in chunks[0].text
    assert "第二章 山路" in chunks[0].text
