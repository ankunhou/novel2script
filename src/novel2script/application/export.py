"""剧本导出用例。"""

import os
from pathlib import Path
from typing import Literal

from novel2script.application.artifacts import load_current_draft
from novel2script.application.lock import ScriptLockService
from novel2script.application.metrics import MetricsService
from novel2script.errors import Novel2ScriptError
from novel2script.exporters import render_fdx, render_fountain, render_markdown, render_pdf
from novel2script.infrastructure.cache import fingerprint, write_stamp
from novel2script.infrastructure.json_store import atomic_write_text, unique_temporary_path
from novel2script.infrastructure.project import ProjectContext, mark_stage

ExportFormat = Literal["fountain", "markdown", "json", "fdx", "pdf"]


class ExportService:
    """从权威结构化剧本生成外部文件。"""

    def __init__(self, context: ProjectContext) -> None:
        self.context = context

    def run(
        self,
        film_number: int,
        output_format: ExportFormat,
        *,
        working: bool = False,
    ) -> Path:
        """导出指定电影；最终交付必须对应当前锁稿。"""

        draft, _, _ = load_current_draft(self.context, film_number)
        current_lock = None
        if not working:
            try:
                current_lock = ScriptLockService(self.context).require_current(film_number)
            except Novel2ScriptError as error:
                raise Novel2ScriptError(
                    f"第 {film_number} 部尚无当前有效锁稿，不能生成最终交付；"
                    "请先锁稿，或显式使用 --working 导出工作稿。"
                ) from error
        extension = {
            "fountain": "fountain",
            "markdown": "md",
            "json": "json",
            "fdx": "fdx",
            "pdf": "pdf",
        }[output_format]
        parent = (
            self.context.paths.output / "pdf"
            if output_format == "pdf"
            else self.context.paths.output
        )
        edition = "working" if working else "final"
        path = parent / f"film-{film_number:02d}-{edition}.{extension}"
        if output_format == "pdf":
            temporary = unique_temporary_path(path)
            try:
                page_count = render_pdf(
                    temporary,
                    draft,
                    self.context.config.project.name,
                )
                os.replace(temporary, path)
            finally:
                temporary.unlink(missing_ok=True)
            metrics = MetricsService(self.context)
            metrics.update_pdf_pages(metrics.run(film_number), page_count)
        elif output_format == "fountain":
            content = render_fountain(draft, self.context.config.project.name)
        elif output_format == "markdown":
            content = render_markdown(draft, self.context.config.project.name)
        elif output_format == "fdx":
            content = render_fdx(draft, self.context.config.project.name)
        else:
            content = draft.model_dump_json(indent=2, exclude_none=True) + "\n"
        if output_format != "pdf":
            self._atomic_write(path, content)
        write_stamp(
            path,
            fingerprint(
                "export-v2",
                draft,
                current_lock,
                output_format,
                edition,
            ),
            self.context.config.model.model_id,
        )
        mark_stage(
            self.context,
            "exported",
            path,
            f"第 {film_number} 部导出为 {output_format}（{edition}）",
        )
        return path

    @staticmethod
    def _atomic_write(path: Path, content: str) -> None:
        atomic_write_text(path, content, newline="\n")
