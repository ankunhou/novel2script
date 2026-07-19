"""长篇小说分块分析和分层故事圣经归并。"""

import asyncio
from pathlib import Path

from pydantic import BaseModel

from novel2script.application.artifacts import load_current_source
from novel2script.application.fingerprints import (
    ANALYSIS_FINGERPRINT_VERSION,
    analysis_input_fingerprint,
)
from novel2script.application.helpers import ProgressCallback, batch_models, no_progress
from novel2script.domain.source import TextChunk
from novel2script.domain.story import ChapterAnalysis, StoryBible
from novel2script.infrastructure.cache import (
    cache_is_current,
    generation_fingerprint,
    schema_fingerprint,
    write_stamp,
)
from novel2script.infrastructure.json_store import read_model, write_model
from novel2script.infrastructure.project import ProjectContext, mark_stage
from novel2script.infrastructure.text import make_packed_chunks
from novel2script.llm import StructuredGenerator
from novel2script.prompts import COMMON_SYSTEM
from novel2script.prompts.story import extraction_prompt, reduction_prompt


class AnalyzeService:
    """把海量局部信息压缩成可用于电影规划的全局故事圣经。"""

    def __init__(
        self,
        context: ProjectContext,
        generator: StructuredGenerator,
        progress: ProgressCallback = no_progress,
    ) -> None:
        self.context = context
        self.generator = generator
        self.progress = progress
        self._semaphore = asyncio.Semaphore(context.config.processing.concurrency)

    @property
    def bible_path(self) -> Path:
        return self.context.paths.artifact("analysis", "story_bible.json")

    def load_chunks(self) -> list[TextChunk]:
        """根据章节索引即时构造分块，不重复保存原文。"""

        return load_source_chunks(self.context)

    async def run(self, force: bool = False) -> StoryBible:
        """分析全部分块，缓存每次调用，并进行树状归并。"""

        manifest, _ = load_current_source(self.context)
        bible_fingerprint = analysis_input_fingerprint(self.context, manifest)
        if not force and cache_is_current(self.bible_path, bible_fingerprint):
            self.progress("复用已有故事圣经")
            return read_model(self.bible_path, StoryBible)

        chunks = self.load_chunks()
        self.progress(f"准备分析 {len(chunks)} 个原著分块")
        analyses = await self._extract_all(chunks, force)
        bible = await self._reduce_all(analyses, force)
        self._assign_stable_ids(bible)
        write_model(self.bible_path, bible)
        write_stamp(
            self.bible_path,
            bible_fingerprint,
            self.context.config.model.model_id,
        )
        mark_stage(
            self.context,
            "analyzed",
            self.bible_path,
            f"由 {len(chunks)} 个分块生成故事圣经",
        )
        return bible

    async def pilot(self, sample_size: int = 3, force: bool = False) -> StoryBible:
        """均匀抽样少量分块，验证模型链路但不更新正式阶段状态。"""

        chunks = self.load_chunks()
        selected = self._sample_chunks(chunks, sample_size)
        self.progress(f"试运行抽取 {len(selected)}/{len(chunks)} 个分块；结果不作为正式故事圣经")
        analyses = await self._extract_all(selected, force)
        bible = await self._reduce_all(analyses, force)
        self._assign_stable_ids(bible)
        path = self.context.paths.artifact(
            "analysis",
            "pilot",
            f"story_bible-sample-{len(selected):02d}.json",
        )
        write_model(path, bible)
        self.progress(f"试运行产物已保存：{path}")
        return bible

    async def _extract_all(
        self,
        chunks: list[TextChunk],
        force: bool,
    ) -> list[ChapterAnalysis]:
        completed = 0

        async def extract(chunk: TextChunk) -> ChapterAnalysis:
            nonlocal completed
            chunk_fingerprint = generation_fingerprint(
                ChapterAnalysis,
                ANALYSIS_FINGERPRINT_VERSION,
                chunk,
                self.context.config.model,
            )
            path = self.context.paths.artifact(
                "analysis",
                "chunks",
                f"{chunk.chunk_id}-{chunk_fingerprint[:12]}.json",
            )
            if not force and cache_is_current(path, chunk_fingerprint):
                result = read_model(path, ChapterAnalysis)
            else:
                async with self._semaphore:
                    result = await self.generator.generate(
                        ChapterAnalysis,
                        system=COMMON_SYSTEM,
                        prompt=extraction_prompt(chunk),
                    )
                result.chunk_id = chunk.chunk_id
                result.chapter_id = chunk.chapter_id
                write_model(path, result)
                write_stamp(path, chunk_fingerprint, self.context.config.model.model_id)
            completed += 1
            self.progress(f"故事提取 {completed}/{len(chunks)}：{chunk.chunk_id}")
            return result

        return list(await asyncio.gather(*(extract(chunk) for chunk in chunks)))

    async def _reduce_all(
        self,
        analyses: list[ChapterAnalysis],
        force: bool,
    ) -> StoryBible:
        current: list[BaseModel] = list(analyses)
        round_number = 1
        max_chars = self.context.config.processing.reduce_batch_chars
        while len(current) > 1 or not isinstance(current[0], StoryBible):
            batches = batch_models(current, max_chars)
            self.progress(f"故事归并第 {round_number} 轮，共 {len(batches)} 批")
            current = list(await self._reduce_round(batches, round_number, force))
            round_number += 1
        return StoryBible.model_validate(current[0])

    async def _reduce_round(
        self,
        batches: list[list[BaseModel]],
        round_number: int,
        force: bool,
    ) -> list[StoryBible]:
        """并发执行同一归并轮次，并保持输入批次顺序。"""

        completed = 0

        async def reduce_one(batch_number: int, batch: list[BaseModel]) -> StoryBible:
            nonlocal completed
            result = await self._reduce_batch(
                batch,
                round_number,
                batch_number,
                force,
            )
            completed += 1
            self.progress(f"故事归并第 {round_number} 轮 {completed}/{len(batches)}")
            return result

        return list(
            await asyncio.gather(
                *(
                    reduce_one(batch_number, batch)
                    for batch_number, batch in enumerate(batches, start=1)
                )
            )
        )

    async def _reduce_batch(
        self,
        batch: list[BaseModel],
        round_number: int,
        batch_number: int,
        force: bool,
    ) -> StoryBible:
        batch_fingerprint = generation_fingerprint(
            StoryBible,
            ANALYSIS_FINGERPRINT_VERSION,
            schema_fingerprint(ChapterAnalysis),
            batch,
            self.context.config.model,
            self.context.config.project.name,
        )
        path = self.context.paths.artifact(
            "analysis",
            "reductions",
            f"round-{round_number:02d}",
            f"batch-{batch_number:03d}-{batch_fingerprint[:12]}.json",
        )
        if not force and cache_is_current(path, batch_fingerprint):
            return read_model(path, StoryBible)
        async with self._semaphore:
            result = await self.generator.generate(
                StoryBible,
                system=COMMON_SYSTEM,
                prompt=reduction_prompt(batch, self.context.config.project.name),
            )
        write_model(path, result)
        write_stamp(path, batch_fingerprint, self.context.config.model.model_id)
        return result

    @staticmethod
    def _assign_stable_ids(bible: StoryBible) -> None:
        for index, character in enumerate(bible.characters, start=1):
            character.character_id = f"CHAR{index:03d}"
        for index, location in enumerate(bible.locations, start=1):
            location.location_id = f"LOC{index:03d}"
        for index, event in enumerate(bible.timeline, start=1):
            event.event_id = f"EVT{index:04d}"
        for index, thread in enumerate(bible.plot_threads, start=1):
            thread.thread_id = f"THR{index:03d}"

    @staticmethod
    def _sample_chunks(chunks: list[TextChunk], sample_size: int) -> list[TextChunk]:
        if sample_size < 1:
            raise ValueError("sample_size 必须大于零。")
        if sample_size >= len(chunks):
            return chunks
        if sample_size == 1:
            return [chunks[0]]
        indices = {
            round(index * (len(chunks) - 1) / (sample_size - 1)) for index in range(sample_size)
        }
        return [chunks[index] for index in sorted(indices)]


def load_source_chunks(context: ProjectContext) -> list[TextChunk]:
    """供分析预览和正式分析共用的分块加载函数。"""

    manifest, text = load_current_source(context)
    processing = context.config.processing
    return make_packed_chunks(
        text,
        manifest.chapters,
        processing.chunk_chars,
        processing.chunk_overlap_chars,
    )
