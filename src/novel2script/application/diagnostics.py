"""不访问网络的本地环境、缓存和人工门诊断。"""

import os
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from pydantic import ValidationError

from novel2script.application.approval import ApprovalService
from novel2script.application.artifacts import load_current_approved, load_current_source
from novel2script.application.status import PipelineStatusService
from novel2script.config import load_runtime_settings
from novel2script.domain.cache import ArtifactStamp
from novel2script.exporters.pdf_fonts import register_cjk_font
from novel2script.infrastructure.cache import artifact_fingerprint
from novel2script.infrastructure.json_store import read_model
from novel2script.infrastructure.project import ProjectContext

DiagnosticState = Literal["正常", "提醒", "错误"]


@dataclass(frozen=True, slots=True)
class DiagnosticCheck:
    label: str
    state: DiagnosticState
    detail: str


class DoctorService:
    """仅检查本地可验证项，不发送模型或网络探测请求。"""

    def __init__(self, context: ProjectContext) -> None:
        self.context = context

    def inspect(self) -> list[DiagnosticCheck]:
        return [
            DiagnosticCheck("项目配置", "正常", str(self.context.paths.config)),
            self._api_key(),
            self._source(),
            self._cache(),
            self._approvals(),
            self._font(),
            self._write_directory(),
            self._nested_projects(),
            self._pipeline(),
        ]

    def _api_key(self) -> DiagnosticCheck:
        settings = load_runtime_settings(self.context.paths.root)
        state: DiagnosticState = "正常" if settings.deepseek_api_key is not None else "提醒"
        detail = "已设置（未发起网络请求）" if state == "正常" else "未设置；本地命令仍可用"
        return DiagnosticCheck("DEEPSEEK_API_KEY", state, detail)

    def _source(self) -> DiagnosticCheck:
        try:
            manifest, _ = load_current_source(self.context)
        except Exception as error:  # 诊断命令必须把损坏的本地产物转为可读结果
            return DiagnosticCheck("原著索引", "提醒", str(error))
        return DiagnosticCheck(
            "原著索引",
            "正常",
            f"{len(manifest.chapters)} 章 / {manifest.total_chars:,} 字符，内容哈希一致",
        )

    def _cache(self) -> DiagnosticCheck:
        metadata = [
            path
            for path in self.context.paths.artifacts.rglob("*.meta.json")
            if not self._is_archived_metadata(path)
        ]
        invalid = 0
        mismatched = 0
        orphaned = 0
        for path in metadata:
            artifact = Path(str(path)[: -len(".meta.json")])
            if not artifact.is_file():
                orphaned += 1
                continue
            try:
                stamp = read_model(path, ArtifactStamp)
                if stamp.artifact_fingerprint != artifact_fingerprint(artifact):
                    mismatched += 1
            except (OSError, ValueError, ValidationError):
                invalid += 1
        state: DiagnosticState = (
            "正常" if invalid == 0 and mismatched == 0 and orphaned == 0 else "提醒"
        )
        return DiagnosticCheck(
            "缓存元数据",
            state,
            f"{len(metadata)} 份；损坏 {invalid}，内容不符 {mismatched}，孤立 {orphaned}",
        )

    def _is_archived_metadata(self, path: Path) -> bool:
        """迁移审计和只读旧链不参与当前缓存健康度统计。"""

        relative = path.relative_to(self.context.paths.artifacts)
        return relative.parts[0] == "migrations" or any(
            part.startswith("legacy-core-") for part in relative.parts
        )

    def _approvals(self) -> DiagnosticCheck:
        try:
            approved, _ = load_current_approved(self.context)
            gate = ApprovalService(self.context)
            total = approved.candidate.film_count * 2
            valid = 0
            for number in range(1, approved.candidate.film_count + 1):
                for stage in ("treatment", "scene_cards"):
                    gate.require(number, stage)
                    valid += 1
        except Exception as error:
            return DiagnosticCheck("人工批准", "提醒", str(error))
        return DiagnosticCheck("人工批准", "正常", f"方案及大纲批准 {valid}/{total} 均为当前")

    def _font(self) -> DiagnosticCheck:
        try:
            font = register_cjk_font()
        except Exception as error:  # 诊断命令必须把字体解析失败转成可读结果
            return DiagnosticCheck("PDF 中文字体", "错误", str(error))
        return DiagnosticCheck("PDF 中文字体", "正常", f"已验证可嵌入：{font.path}")

    def _write_directory(self) -> DiagnosticCheck:
        writable = os.access(self.context.paths.runtime, os.W_OK) and os.access(
            self.context.paths.output,
            os.W_OK,
        )
        state: DiagnosticState = "正常" if writable else "错误"
        return DiagnosticCheck(
            "本地写入", state, "运行状态和输出目录可写" if writable else "目录不可写"
        )

    def _pipeline(self) -> DiagnosticCheck:
        status = PipelineStatusService(self.context).inspect()
        complete = all(stage.health == "当前" for stage in status.stages)
        state: DiagnosticState = "正常" if complete else "提醒"
        return DiagnosticCheck("当前依赖链", state, f"下一步：{status.next_command}")

    def _nested_projects(self) -> DiagnosticCheck:
        ignored = {".git", ".novel2script", ".uv-cache", ".venv", "artifacts", "dist"}
        found: list[Path] = []
        for directory, names, files in os.walk(self.context.paths.root):
            names[:] = [name for name in names if name not in ignored]
            current = Path(directory)
            if current != self.context.paths.root and "novel2script.toml" in files:
                found.append(current / "novel2script.toml")
        if not found:
            return DiagnosticCheck("嵌套项目", "正常", "未发现会切换上下文的子项目配置")
        relative = "、".join(str(path.relative_to(self.context.paths.root)) for path in found[:5])
        return DiagnosticCheck(
            "嵌套项目",
            "提醒",
            f"发现 {len(found)} 个子项目配置：{relative}；执行命令时请显式使用 --project",
        )
