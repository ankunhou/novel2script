"""规范化原著与章节索引必须能确定性复算。"""

import pytest

from novel2script.application.artifacts import load_current_source
from novel2script.application.ingest import IngestService
from novel2script.domain.source import SourceManifest
from novel2script.errors import Novel2ScriptError
from novel2script.infrastructure.json_store import read_model, write_model
from novel2script.infrastructure.project import initialize_project


def test_manifest_chapter_index_is_recomputed_from_source(tmp_path) -> None:
    context = initialize_project(tmp_path / "索引项目", "索引项目")
    source = tmp_path / "原著.txt"
    source.write_text(
        "第一章 出发\n林舟离开故乡。\n\n第二章 归来\n林舟带着真相回来。", encoding="utf-8"
    )
    IngestService(context).run(source)
    path = context.paths.artifact("source", "manifest.json")
    manifest = read_model(path, SourceManifest)
    manifest.chapters[0].end -= 1
    manifest.chapters[0].char_count -= 1
    write_model(path, manifest)

    with pytest.raises(Novel2ScriptError, match="章节索引"):
        load_current_source(context)
