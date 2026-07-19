"""本地原著导入用例。"""

from datetime import UTC, datetime
from pathlib import Path

from novel2script.domain.source import SourceManifest
from novel2script.errors import Novel2ScriptError
from novel2script.infrastructure.json_store import atomic_write_text, write_model
from novel2script.infrastructure.project import ProjectContext, mark_stage
from novel2script.infrastructure.text import read_chinese_text, sha256_text, split_chapters


class IngestService:
    """读取原著，保存规范化副本和章节索引。"""

    def __init__(self, context: ProjectContext) -> None:
        self.context = context

    @property
    def manifest_path(self) -> Path:
        return self.context.paths.artifact("source", "manifest.json")

    @property
    def normalized_path(self) -> Path:
        return self.context.paths.artifact("source", "normalized.txt")

    def run(self, source: Path, force: bool = False) -> SourceManifest:
        """执行纯本地导入；重复输入默认复用已有产物。"""

        source = source.expanduser().resolve()
        if not source.is_file():
            raise Novel2ScriptError(f"原著文件不存在：{source}")
        if self.manifest_path.exists() and not force:
            raise Novel2ScriptError("原著已经导入；如需替换，请增加 --force。")

        text, encoding = read_chinese_text(source)
        if not text.strip():
            raise Novel2ScriptError("原著文件为空。")
        chapters = split_chapters(text, self.context.config.processing.chapter_pattern)

        atomic_write_text(self.normalized_path, text, newline="\n")

        manifest = SourceManifest(
            source_name=source.name,
            source_path=str(source),
            normalized_path=str(self.normalized_path.relative_to(self.context.paths.root)),
            detected_encoding=encoding,
            sha256=sha256_text(text),
            total_chars=len(text),
            imported_at=datetime.now(UTC),
            chapters=chapters,
        )
        write_model(self.manifest_path, manifest)
        mark_stage(
            self.context,
            "ingested",
            self.manifest_path,
            f"导入 {len(chapters)} 章，共 {len(text):,} 字符",
        )
        return manifest
