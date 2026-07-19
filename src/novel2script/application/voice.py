"""人物语言档案生成和当前性验证。"""

from datetime import UTC, datetime
from pathlib import Path

from novel2script.application.artifacts import (
    load_current_approved,
    load_current_outline,
    load_optional_current_voice_bible,
)
from novel2script.application.fingerprints import voice_input_fingerprint
from novel2script.application.helpers import ProgressCallback, no_progress
from novel2script.domain.quality import VoiceBible, VoiceBibleResult
from novel2script.errors import Novel2ScriptError
from novel2script.infrastructure.cache import cache_is_current, write_stamp
from novel2script.infrastructure.json_store import read_model, write_model
from novel2script.infrastructure.project import ProjectContext
from novel2script.llm import StructuredGenerator
from novel2script.prompts import COMMON_SYSTEM
from novel2script.prompts.quality import voice_bible_prompt


class VoiceBibleService:
    """建立并加载约束逐场对白的人物声音规则。"""

    def __init__(
        self,
        context: ProjectContext,
        generator: StructuredGenerator | None = None,
        progress: ProgressCallback = no_progress,
    ) -> None:
        self.context = context
        self.generator = generator
        self.progress = progress

    @property
    def path(self) -> Path:
        return self.context.paths.artifact("analysis", "voice_bible.json")

    async def run(self, force: bool = False) -> VoiceBible:
        approved, bible = load_current_approved(self.context)
        outlines = [
            load_current_outline(self.context, number)[0]
            for number in range(1, approved.candidate.film_count + 1)
        ]
        input_key = voice_input_fingerprint(self.context, bible, outlines)
        if not force and cache_is_current(self.path, input_key):
            return read_model(self.path, VoiceBible)
        if self.generator is None:
            raise Novel2ScriptError("生成人物语言档案需要模型生成器。")
        self.progress("正在建立主要人物语言档案")
        result = await self.generator.generate(
            VoiceBibleResult,
            system=COMMON_SYSTEM,
            prompt=voice_bible_prompt(bible, outlines),
        )
        voice_bible = VoiceBible(generated_at=datetime.now(UTC), profiles=result.profiles)
        write_model(self.path, voice_bible)
        write_stamp(self.path, input_key, self.context.config.model.model_id)
        return voice_bible

    def load_optional(self) -> VoiceBible | None:
        return load_optional_current_voice_bible(self.context)
