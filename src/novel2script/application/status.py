"""从当前依赖链计算项目健康状态，而不是复述历史成功记录。"""

from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from pydantic import ValidationError

from novel2script.application.approval import ApprovalService
from novel2script.application.artifacts import (
    load_current_approved,
    load_current_bible,
    load_current_draft,
    load_current_outline,
    load_current_plan,
    load_current_review,
    load_current_source,
    load_optional_current_voice_bible,
)
from novel2script.application.lock import ScriptLockService
from novel2script.domain.adaptation import SeriesContinuityBible
from novel2script.errors import Novel2ScriptError
from novel2script.infrastructure.cache import cache_is_current, fingerprint
from novel2script.infrastructure.project import ProjectContext

Health = Literal["当前", "过期", "缺失"]


@dataclass(frozen=True, slots=True)
class StageHealth:
    label: str
    health: Health
    detail: str
    command: str


@dataclass(frozen=True, slots=True)
class ProjectHealth:
    stages: list[StageHealth]
    next_command: str


class PipelineStatusService:
    """依次验证权威产物及人工门，返回第一个可执行下一步。"""

    def __init__(self, context: ProjectContext) -> None:
        self.context = context
        self.stages: list[StageHealth] = []

    def inspect(self) -> ProjectHealth:
        self.stages = []
        if not self._probe(
            "原著索引",
            [self._artifact("source", "manifest.json")],
            "n2s ingest <原著文件>",
            lambda: load_current_source(self.context),
        ):
            return self._finish()
        if not self._probe(
            "故事圣经",
            [self._artifact("analysis", "story_bible.json")],
            "n2s analyze",
            lambda: load_current_bible(self.context),
        ):
            return self._finish()
        if not self._probe(
            "候选方案",
            [self._artifact("plans", "candidates.json")],
            "n2s plan",
            lambda: load_current_plan(self.context),
        ):
            return self._finish()
        approved_path = self._artifact("plans", "approved.json")
        if not self._probe(
            "方案批准",
            [approved_path],
            "n2s plan-list，然后运行 n2s approve <candidate-id>",
            lambda: load_current_approved(self.context),
        ):
            return self._finish()
        approved, _ = load_current_approved(self.context)
        numbers = range(1, approved.candidate.film_count + 1)
        outline_paths = [self._artifact("outlines", f"film-{n:02d}.json") for n in numbers]
        if not self._probe(
            "Treatment 与场景卡",
            outline_paths,
            "n2s outline",
            lambda: [load_current_outline(self.context, n) for n in numbers],
        ):
            return self._finish()
        approval_paths = [
            self._artifact("approvals", f"film-{n:02d}.{stage}.json")
            for n in numbers
            for stage in ("treatment", "scene_cards")
        ]
        if not self._probe(
            "大纲人工批准",
            approval_paths,
            "n2s approve-stage treatment --film <编号>",
            lambda: [
                ApprovalService(self.context).require(n, stage)
                for n in numbers
                for stage in ("treatment", "scene_cards")
            ],
        ):
            return self._finish()
        if not self._probe(
            "人物语言档案",
            [self._artifact("analysis", "voice_bible.json")],
            "n2s voice-bible",
            self._require_voice,
        ):
            return self._finish()
        if approved.candidate.film_count > 1 and not self._probe(
            "系列连续性",
            [self._artifact("outlines", "series_continuity.json")],
            "n2s continuity",
            self._load_continuity,
        ):
            return self._finish()
        draft_paths = [self._artifact("drafts", f"film-{n:02d}.json") for n in numbers]
        if not self._probe(
            "剧本正文",
            draft_paths,
            "n2s draft --film <编号>",
            lambda: [load_current_draft(self.context, n) for n in numbers],
        ):
            return self._finish()
        review_paths = [self._artifact("reviews", f"film-{n:02d}.json") for n in numbers]
        if not self._probe(
            "审查报告",
            review_paths,
            "n2s review --film <编号>",
            lambda: [load_current_review(self.context, n) for n in numbers],
        ):
            return self._finish()
        lock_paths = [self._artifact("locks", f"film-{n:02d}.json") for n in numbers]
        locks = ScriptLockService(self.context)
        if not self._probe(
            "当前锁稿",
            lock_paths,
            "n2s lock --film <编号>",
            lambda: [locks.require_current(n) for n in numbers],
        ):
            return self._finish()
        export_paths = [
            self.context.paths.output
            / ("pdf" if fmt == "pdf" else "")
            / f"film-{n:02d}-final.{fmt}"
            for n in numbers
            for fmt in ("fountain", "fdx", "pdf")
        ]
        self._probe(
            "最终交付",
            export_paths,
            "n2s export --film <编号> --format <格式>",
            lambda: self._validate_exports(numbers),
        )
        return self._finish()

    def _validate_exports(self, numbers: range) -> None:
        for number in numbers:
            draft, _, _ = load_current_draft(self.context, number)
            lock = ScriptLockService(self.context).require_current(number)
            for output_format in ("fountain", "fdx", "pdf"):
                parent = self.context.paths.output / ("pdf" if output_format == "pdf" else "")
                path = parent / f"film-{number:02d}-final.{output_format}"
                expected = fingerprint("export-v2", draft, lock, output_format, "final")
                if not cache_is_current(path, expected):
                    raise Novel2ScriptError(f"最终交付不存在或已过期：{path.name}")

    def _probe(
        self,
        label: str,
        paths: list[Path],
        command: str,
        loader: Callable[[], object],
    ) -> bool:
        try:
            loader()
        except (Novel2ScriptError, OSError, ValidationError, ValueError) as error:
            health: Health = "过期" if any(path.exists() for path in paths) else "缺失"
            self.stages.append(StageHealth(label, health, str(error), command))
            return False
        self.stages.append(StageHealth(label, "当前", "依赖验证通过", command))
        return True

    def _require_voice(self) -> None:
        if load_optional_current_voice_bible(self.context) is None:
            raise Novel2ScriptError("人物语言档案不存在。")

    def _load_continuity(self) -> SeriesContinuityBible:
        from novel2script.application.artifacts import load_current_continuity

        return load_current_continuity(self.context)

    def _finish(self) -> ProjectHealth:
        next_command = next(
            (stage.command for stage in self.stages if stage.health != "当前"),
            "全部当前，无待执行步骤。",
        )
        return ProjectHealth(stages=list(self.stages), next_command=next_command)

    def _artifact(self, *parts: str) -> Path:
        return self.context.paths.artifact(*parts)
