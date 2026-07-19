"""根据场景卡顺序生成单部电影剧本。"""

from datetime import UTC, datetime
from pathlib import Path

from novel2script.application.approval import ApprovalService
from novel2script.application.artifacts import (
    load_current_approved,
    load_current_continuity,
    load_current_outline,
)
from novel2script.application.fingerprints import (
    draft_input_fingerprint,
    scene_draft_input_fingerprint,
)
from novel2script.application.helpers import (
    ProgressCallback,
    continuity_context_for_film,
    no_progress,
    story_context_for_cards,
)
from novel2script.application.lock import ScriptLockService
from novel2script.application.source_refs import enforce_scene_source_refs
from novel2script.application.voice import VoiceBibleService
from novel2script.domain.screenplay import FilmDraft, SceneDraft
from novel2script.infrastructure.cache import cache_is_current, write_stamp
from novel2script.infrastructure.json_store import read_model, write_model
from novel2script.infrastructure.project import ProjectContext, mark_stage
from novel2script.llm import StructuredGenerator
from novel2script.prompts import COMMON_SYSTEM
from novel2script.prompts.screenplay import draft_scene_prompt


class DraftService:
    """相邻场景串行生成，保证人物和信息状态连续。"""

    def __init__(
        self,
        context: ProjectContext,
        generator: StructuredGenerator,
        progress: ProgressCallback = no_progress,
    ) -> None:
        self.context = context
        self.generator = generator
        self.progress = progress

    def draft_path(self, film_number: int) -> Path:
        return self.context.paths.artifact("drafts", f"film-{film_number:02d}.json")

    def scene_path(self, film_number: int, scene_id: str) -> Path:
        return self.context.paths.artifact(
            "drafts",
            f"film-{film_number:02d}",
            "scenes",
            f"{scene_id}.json",
        )

    async def run(self, film_number: int, force: bool = False) -> FilmDraft:
        """逐场生成并立即落盘，进程中断后可从下一场继续。"""

        final_path = self.draft_path(film_number)
        outline, bible = load_current_outline(self.context, film_number)
        approvals = ApprovalService(self.context)
        approvals.require(film_number, "treatment")
        approvals.require(film_number, "scene_cards")
        approved, _ = load_current_approved(self.context)
        continuity = (
            load_current_continuity(self.context) if approved.candidate.film_count > 1 else None
        )
        series_context = continuity_context_for_film(continuity, film_number)
        voice_bible = VoiceBibleService(self.context).load_optional()
        draft_fingerprint = draft_input_fingerprint(
            self.context,
            outline,
            bible,
            continuity,
            voice_bible,
        )
        if not force and cache_is_current(final_path, draft_fingerprint):
            self.progress(f"复用第 {film_number} 部完整剧本")
            return read_model(final_path, FilmDraft)
        ScriptLockService(self.context).require_regeneration_allowed(film_number)
        scenes: list[SceneDraft] = []
        previous_summary = ""
        total = len(outline.scenes)
        for index, card in enumerate(outline.scenes):
            path = self.scene_path(film_number, card.scene_id)
            next_card = outline.scenes[index + 1] if index + 1 < total else None
            story_context = story_context_for_cards(bible, [card])
            if series_context is not None:
                story_context["series_continuity"] = series_context
            if voice_bible is not None:
                story_context["voice_profiles"] = [
                    profile.model_dump()
                    for profile in voice_bible.profiles
                    if profile.character in card.characters
                ]
            scene_fingerprint = scene_draft_input_fingerprint(
                self.context,
                outline,
                card,
                story_context,
                previous_summary,
                next_card,
            )
            if not force and cache_is_current(path, scene_fingerprint):
                scene = read_model(path, SceneDraft)
                should_write = False
            else:
                self.progress(f"编写场景 {index + 1}/{total}：{card.scene_id}")
                scene = await self.generator.generate(
                    SceneDraft,
                    system=COMMON_SYSTEM,
                    prompt=draft_scene_prompt(
                        outline,
                        card,
                        story_context,
                        previous_summary,
                        next_card,
                    ),
                    creative=True,
                )
                scene.scene_id = card.scene_id
                scene.heading = card.heading
                should_write = True
            enforce_scene_source_refs(scene, card.source_refs)
            if should_write:
                write_model(path, scene)
                write_stamp(path, scene_fingerprint, self.context.config.model.model_id)
            scenes.append(scene)
            previous_summary = scene.summary

        draft = FilmDraft(
            film_number=film_number,
            title=outline.treatment.title,
            generated_at=datetime.now(UTC),
            scenes=scenes,
        )
        write_model(final_path, draft)
        write_stamp(final_path, draft_fingerprint, self.context.config.model.model_id)
        mark_stage(
            self.context,
            "drafted",
            final_path,
            f"第 {film_number} 部共生成 {len(scenes)} 场",
        )
        return draft
