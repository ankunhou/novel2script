"""建立跨电影人物和线索状态账本。"""

from pathlib import Path

from novel2script.application.approval import ApprovalService
from novel2script.application.artifacts import (
    load_current_approved,
    load_current_outline,
)
from novel2script.application.fingerprints import continuity_input_fingerprint
from novel2script.application.helpers import ProgressCallback, no_progress
from novel2script.domain.adaptation import SeriesContinuityBible
from novel2script.errors import ModelOutputError
from novel2script.infrastructure.cache import cache_is_current, write_stamp
from novel2script.infrastructure.json_store import read_model, write_model
from novel2script.infrastructure.project import ProjectContext, mark_stage
from novel2script.llm import StructuredGenerator
from novel2script.prompts import COMMON_SYSTEM
from novel2script.prompts.adaptation import continuity_prompt


class ContinuityService:
    """在全部 Treatment 完成后生成系列级连续性圣经。"""

    def __init__(
        self,
        context: ProjectContext,
        generator: StructuredGenerator,
        progress: ProgressCallback = no_progress,
    ) -> None:
        self.context = context
        self.generator = generator
        self.progress = progress

    @property
    def path(self) -> Path:
        return self.context.paths.artifact("outlines", "series_continuity.json")

    async def run(self, force: bool = False) -> SeriesContinuityBible:
        """读取当前所有电影大纲并生成可验证的交接状态。"""

        approved, bible = load_current_approved(self.context)
        outlines = [
            load_current_outline(self.context, number)[0]
            for number in range(1, approved.candidate.film_count + 1)
        ]
        approvals = ApprovalService(self.context)
        for number in range(1, approved.candidate.film_count + 1):
            approvals.require(number, "treatment")
            approvals.require(number, "scene_cards")
        treatments = [outline.treatment for outline in outlines]
        input_fingerprint = continuity_input_fingerprint(
            self.context,
            bible,
            approved,
            treatments,
        )
        if not force and cache_is_current(self.path, input_fingerprint):
            self.progress("复用已有系列连续性圣经")
            return read_model(self.path, SeriesContinuityBible)

        self.progress(f"正在建立 {len(treatments)} 部电影的连续性圣经")
        continuity = await self.generator.generate(
            SeriesContinuityBible,
            system=COMMON_SYSTEM,
            prompt=continuity_prompt(approved, treatments),
        )
        if len(continuity.films) != approved.candidate.film_count:
            raise ModelOutputError(
                "系列连续性圣经的电影数量与已批准方案不一致，请使用 --force 重试。"
            )
        for number, state in enumerate(continuity.films, start=1):
            state.film_number = number
        write_model(self.path, continuity)
        write_stamp(self.path, input_fingerprint, self.context.config.model.model_id)
        mark_stage(
            self.context,
            "continuity",
            self.path,
            f"已建立 {len(continuity.films)} 部电影的跨部状态账本",
        )
        return continuity
