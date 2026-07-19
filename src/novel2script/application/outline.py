"""从已批准方案生成每部电影的 Treatment 和场景卡。"""

from pathlib import Path

from novel2script.application.artifacts import (
    load_current_approved,
    load_current_outline,
    outline_input_fingerprint,
)
from novel2script.application.helpers import ProgressCallback, no_progress
from novel2script.domain.adaptation import (
    ApprovedPlan,
    FilmOutline,
    FilmTreatment,
    SceneCardList,
)
from novel2script.domain.story import StoryBible
from novel2script.errors import ModelOutputError, Novel2ScriptError
from novel2script.infrastructure.cache import cache_is_current, write_stamp
from novel2script.infrastructure.json_store import read_model, write_model
from novel2script.infrastructure.project import ProjectContext, mark_stage
from novel2script.llm import StructuredGenerator
from novel2script.prompts import COMMON_SYSTEM
from novel2script.prompts.adaptation import scene_cards_prompt, treatment_prompt


class OutlineService:
    """逐部生成并缓存电影大纲。"""

    def __init__(
        self,
        context: ProjectContext,
        generator: StructuredGenerator,
        progress: ProgressCallback = no_progress,
    ) -> None:
        self.context = context
        self.generator = generator
        self.progress = progress

    def outline_path(self, film_number: int) -> Path:
        return self.context.paths.artifact("outlines", f"film-{film_number:02d}.json")

    async def run(
        self,
        film_number: int | None = None,
        force: bool = False,
    ) -> list[FilmOutline]:
        """生成指定电影或已批准方案中的所有电影。"""

        approved, bible = load_current_approved(self.context)
        numbers = self._select_film_numbers(approved, film_number)
        outlines: list[FilmOutline] = []
        previous_treatments = [
            load_current_outline(self.context, number)[0].treatment
            for number in range(1, numbers[0])
        ]
        for number in numbers:
            path = self.outline_path(number)
            outline_fingerprint = outline_input_fingerprint(
                self.context,
                bible,
                approved,
                number,
                previous_treatments,
            )
            if not force and cache_is_current(path, outline_fingerprint):
                self.progress(f"复用第 {number} 部电影大纲")
                outline = read_model(path, FilmOutline)
                outlines.append(outline)
                previous_treatments.append(outline.treatment)
                continue
            self.progress(f"正在生成第 {number} 部电影 Treatment")
            treatment = await self.generator.generate(
                FilmTreatment,
                system=COMMON_SYSTEM,
                prompt=treatment_prompt(
                    bible,
                    approved.candidate,
                    number,
                    approved.target_runtime_minutes,
                    previous_treatments,
                    structure=self.context.config.adaptation.structure,
                ),
                creative=True,
            )
            treatment.film_number = number
            treatment.target_runtime_minutes = approved.target_runtime_minutes
            self._validate_treatment(
                treatment,
                bible,
                self.context.config.adaptation.structure,
            )
            self.progress(f"正在拆分第 {number} 部电影场景卡")
            card_list = await self.generator.generate(
                SceneCardList,
                system=COMMON_SYSTEM,
                prompt=scene_cards_prompt(treatment),
                creative=True,
            )
            self._normalize_scene_cards(card_list, number)
            self._validate_scene_cards(card_list, treatment)
            outline = FilmOutline(treatment=treatment, scenes=card_list.scenes)
            write_model(path, outline)
            write_stamp(path, outline_fingerprint, self.context.config.model.model_id)
            outlines.append(outline)
            previous_treatments.append(outline.treatment)
        mark_stage(
            self.context,
            "outlined",
            self.outline_path(numbers[-1]),
            f"已生成电影大纲：{', '.join(map(str, numbers))}",
        )
        return outlines

    @staticmethod
    def _select_film_numbers(
        approved: ApprovedPlan,
        requested: int | None,
    ) -> list[int]:
        if requested is None:
            return list(range(1, approved.candidate.film_count + 1))
        if not 1 <= requested <= approved.candidate.film_count:
            raise Novel2ScriptError(f"电影编号应在 1 到 {approved.candidate.film_count} 之间。")
        return [requested]

    @staticmethod
    def _normalize_scene_cards(cards: SceneCardList, film_number: int) -> None:
        for ordinal, card in enumerate(cards.scenes, start=1):
            card.ordinal = ordinal
            card.scene_id = f"F{film_number:02d}-S{ordinal:03d}"

    @staticmethod
    def _validate_treatment(
        treatment: FilmTreatment,
        bible: StoryBible,
        structure: str = "custom",
    ) -> None:
        """校验 Sequence 编排、时长预算和原著依据。"""

        numbers = [item.sequence_number for item in treatment.sequences]
        if numbers != list(range(1, len(numbers) + 1)):
            raise ModelOutputError("Treatment 的 Sequence 必须从 1 开始连续且不重复。")
        expected_acts = {
            "three_act": {1, 2, 3},
            "five_act": {1, 2, 3, 4, 5},
        }.get(structure)
        actual_acts = {item.act for item in treatment.sequences}
        if expected_acts is not None and actual_acts != expected_acts:
            raise ModelOutputError(
                f"{structure} 结构必须完整覆盖幕编号 "
                f"{sorted(expected_acts)}，实际为 {sorted(actual_acts)}。"
            )
        OutlineService._validate_budget(
            sum(item.target_minutes for item in treatment.sequences),
            treatment.target_runtime_minutes,
            "Treatment Sequence",
        )
        allowed_refs = _bible_source_refs(bible)
        unknown_refs = {
            ref.chunk_id
            for sequence in treatment.sequences
            for ref in sequence.source_refs
            if ref.chunk_id not in allowed_refs
        }
        if unknown_refs:
            raise ModelOutputError(
                f"Treatment 引用了故事圣经中不存在的原著分块：{sorted(unknown_refs)}"
            )

    @staticmethod
    def _validate_scene_cards(cards: SceneCardList, treatment: FilmTreatment) -> None:
        """场景卡落盘前验证覆盖、标识、预算和引用边界。"""

        expected_sequences = {item.sequence_number for item in treatment.sequences}
        actual_sequences = {item.sequence_number for item in cards.scenes}
        if actual_sequences != expected_sequences:
            missing = sorted(expected_sequences - actual_sequences)
            unknown = sorted(actual_sequences - expected_sequences)
            raise ModelOutputError(
                f"场景卡未完整覆盖 Treatment Sequence；"
                f"缺失 {missing or '无'}，未知 {unknown or '无'}。"
            )
        ids = [item.scene_id for item in cards.scenes]
        ordinals = [item.ordinal for item in cards.scenes]
        if len(ids) != len(set(ids)) or ordinals != list(range(1, len(cards.scenes) + 1)):
            raise ModelOutputError("场景 ID 必须唯一，ordinal 必须从 1 开始连续。")
        expected_ids = [
            f"F{treatment.film_number:02d}-S{ordinal:03d}"
            for ordinal in range(1, len(cards.scenes) + 1)
        ]
        if ids != expected_ids:
            raise ModelOutputError("场景 ID 与电影编号或场景顺序不一致。")
        OutlineService._validate_budget(
            sum(item.target_minutes for item in cards.scenes),
            treatment.target_runtime_minutes,
            "场景卡",
        )
        allowed_refs = {
            ref.chunk_id for sequence in treatment.sequences for ref in sequence.source_refs
        }
        unknown_refs = {
            ref.chunk_id
            for card in cards.scenes
            for ref in card.source_refs
            if ref.chunk_id not in allowed_refs
        }
        if unknown_refs:
            raise ModelOutputError(f"场景卡虚构了原著引用：{sorted(unknown_refs)}")

    @staticmethod
    def _validate_budget(actual: float, target: float, label: str) -> None:
        if not target * 0.9 <= actual <= target * 1.1:
            raise ModelOutputError(
                f"{label} 预算合计 {actual:.1f} 分钟，未落在目标 {target:.1f} 分钟的 90%～110%。"
            )


def _bible_source_refs(bible: StoryBible) -> set[str]:
    return (
        {ref.chunk_id for item in bible.characters for ref in item.source_refs}
        | {ref.chunk_id for item in bible.locations for ref in item.source_refs}
        | {ref.chunk_id for item in bible.timeline for ref in item.source_refs}
        | {ref.chunk_id for item in bible.plot_threads for ref in item.source_refs}
    )
