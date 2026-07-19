"""篇幅严重不足时生成并人工应用场景卡重规划提案。"""

from datetime import UTC, datetime
from pathlib import Path

from novel2script.application.artifacts import load_current_draft
from novel2script.application.lock import ScriptLockService
from novel2script.application.metrics import MetricsService
from novel2script.domain.adaptation import (
    FilmOutline,
    SceneCardReplanApplication,
    SceneCardReplanProposal,
    SceneCardReplanResult,
)
from novel2script.domain.metrics import FilmLengthReport
from novel2script.domain.screenplay import FilmDraft
from novel2script.errors import ModelOutputError, Novel2ScriptError
from novel2script.infrastructure.cache import (
    cache_is_current,
    fingerprint,
    generation_fingerprint,
    refresh_stamp,
    write_stamp,
)
from novel2script.infrastructure.json_store import read_model, write_model
from novel2script.infrastructure.project import ProjectContext, mark_stage
from novel2script.llm import StructuredGenerator
from novel2script.prompts import COMMON_SYSTEM
from novel2script.prompts.adaptation import scene_card_replan_prompt

REPLAN_VERSION = "scene-card-replan-v1"


class SceneCardReplanService:
    """把结构性扩容作为显式提案，禁止自动覆盖已批准场景卡。"""

    def __init__(self, context: ProjectContext, generator: StructuredGenerator | None) -> None:
        self.context = context
        self.generator = generator

    async def propose(
        self,
        film_number: int,
        report: FilmLengthReport | None = None,
    ) -> SceneCardReplanProposal:
        draft, outline, _ = load_current_draft(self.context, film_number)
        length = report or MetricsService(self.context).run(film_number)
        input_key = self._input_fingerprint(outline, draft, length)
        path = self._proposal_path(film_number)
        if cache_is_current(path, input_key):
            return read_model(path, SceneCardReplanProposal)
        if self.generator is None:
            raise Novel2ScriptError("生成场景卡重规划提案需要模型生成器。")
        result = await self.generator.generate(
            SceneCardReplanResult,
            system=COMMON_SYSTEM,
            prompt=scene_card_replan_prompt(outline, length),
            creative=True,
        )
        self._normalize_and_validate(result, outline)
        proposal = SceneCardReplanProposal(
            film_number=film_number,
            created_at=datetime.now(UTC),
            input_fingerprint=input_key,
            rationale=result.rationale,
            previous_scene_count=len(outline.scenes),
            target_minutes=length.target_minutes,
            proposed_minutes=sum(scene.target_minutes for scene in result.scenes),
            scenes=result.scenes,
        )
        write_model(path, proposal)
        write_stamp(path, input_key, self.context.config.model.model_id)
        return proposal

    def apply(self, film_number: int, note: str = "") -> SceneCardReplanApplication:
        """应用当前提案；之后现有场景卡批准和剧本缓存会自然失效。"""

        ScriptLockService(self.context).require_regeneration_allowed(film_number)
        draft, outline, _ = load_current_draft(self.context, film_number)
        length = MetricsService(self.context).run(film_number)
        input_key = self._input_fingerprint(outline, draft, length)
        path = self._proposal_path(film_number)
        if not cache_is_current(path, input_key):
            raise Novel2ScriptError("场景卡重规划提案不存在或已过期，请重新运行 n2s converge。")
        proposal = read_model(path, SceneCardReplanProposal)
        if proposal.input_fingerprint != input_key:
            raise Novel2ScriptError("场景卡重规划提案与当前剧本不匹配。")
        outline_path = self.context.paths.artifact("outlines", f"film-{film_number:02d}.json")
        write_model(
            outline_path,
            FilmOutline(treatment=outline.treatment, scenes=proposal.scenes),
        )
        refresh_stamp(outline_path)
        proposal_key = fingerprint(proposal)
        application = SceneCardReplanApplication(
            film_number=film_number,
            applied_at=datetime.now(UTC),
            proposal_fingerprint=proposal_key,
            note=note,
        )
        write_model(self._application_path(film_number, proposal_key), application)
        mark_stage(
            self.context,
            "outlined",
            outline_path,
            f"第 {film_number} 部已人工应用篇幅重规划提案",
        )
        return application

    @staticmethod
    def _normalize_and_validate(
        result: SceneCardReplanResult,
        outline: FilmOutline,
    ) -> None:
        film_number = outline.treatment.film_number
        valid_sequences = {item.sequence_number for item in outline.treatment.sequences}
        allowed_refs = {
            ref.chunk_id for item in outline.treatment.sequences for ref in item.source_refs
        } | {ref.chunk_id for item in outline.scenes for ref in item.source_refs}
        for ordinal, card in enumerate(result.scenes, start=1):
            card.ordinal = ordinal
            card.scene_id = f"F{film_number:02d}-S{ordinal:03d}"
            if card.sequence_number not in valid_sequences:
                raise ModelOutputError(f"重规划场景引用未知 Sequence：{card.sequence_number}")
            unknown_refs = {ref.chunk_id for ref in card.source_refs} - allowed_refs
            if unknown_refs:
                raise ModelOutputError(f"重规划场景虚构了原著引用：{sorted(unknown_refs)}")
        target = outline.treatment.target_runtime_minutes
        total = sum(card.target_minutes for card in result.scenes)
        if not target * 0.9 <= total <= target * 1.1:
            raise ModelOutputError(
                f"重规划场景预算合计 {total:.1f} 分钟，未落在目标 {target} 分钟的 90%～110%。"
            )

    def _proposal_path(self, film_number: int) -> Path:
        return self.context.paths.artifact("outlines", "replans", f"film-{film_number:02d}.json")

    def _input_fingerprint(
        self,
        outline: FilmOutline,
        draft: FilmDraft,
        length: FilmLengthReport,
    ) -> str:
        stable_length = length.model_dump(exclude={"calculated_at", "rendered_pdf_pages"})
        return generation_fingerprint(
            (SceneCardReplanResult, SceneCardReplanProposal),
            REPLAN_VERSION,
            outline,
            draft,
            stable_length,
            self.context.config.model,
        )

    def _application_path(self, film_number: int, proposal_key: str) -> Path:
        return self.context.paths.artifact(
            "outlines",
            "replans",
            f"film-{film_number:02d}.{proposal_key[:12]}.applied.json",
        )
