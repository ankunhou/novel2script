"""缓存必须随真实输入变化失效，并拒绝未经登记的产物改写。"""

import asyncio

import pytest
from pydantic import BaseModel

import novel2script.application.artifacts as artifact_loaders
from novel2script.application.analyze import AnalyzeService
from novel2script.application.approval import ApprovalService
from novel2script.application.artifacts import (
    load_current_approved,
    load_current_bible,
    load_current_continuity,
    load_current_outline,
    load_current_review,
    review_input_fingerprint,
)
from novel2script.application.continuity import ContinuityService
from novel2script.application.draft import DraftService
from novel2script.application.ingest import IngestService
from novel2script.application.outline import OutlineService
from novel2script.application.planning import PlanningService
from novel2script.application.review import ReviewService
from novel2script.application.source_refs import enforce_scene_source_refs
from novel2script.application.voice import VoiceBibleService
from novel2script.domain.quality import VoiceBibleResult
from novel2script.domain.screenplay import SceneDraft
from novel2script.domain.story import ChapterAnalysis, SourceReference
from novel2script.errors import Novel2ScriptError
from novel2script.infrastructure.cache import (
    cache_is_current,
    generation_fingerprint,
    refresh_stamp,
    write_stamp,
)
from novel2script.infrastructure.json_store import read_model, write_model
from novel2script.infrastructure.project import initialize_project
from tests.fakes import FakeGenerator


def test_replacing_source_invalidates_bible_plan_and_approval(tmp_path) -> None:
    context, generator, source = _analyzed_project(tmp_path)
    asyncio.run(PlanningService(context, generator).run(films=2, runtime=110))
    PlanningService(context).approve("candidate-01")

    replacement = tmp_path / "新原著.txt"
    replacement.write_text("第一章 新故事\n顾青走进雪山。", encoding="utf-8")
    IngestService(context).run(replacement, force=True)

    with pytest.raises(Novel2ScriptError, match=r"故事圣经.*过期"):
        load_current_bible(context)
    with pytest.raises(Novel2ScriptError, match=r"故事圣经.*过期"):
        PlanningService(context).approve("candidate-01")

    asyncio.run(AnalyzeService(context, generator).run())
    with pytest.raises(Novel2ScriptError, match="候选方案不存在或已过期"):
        PlanningService(context).approve("candidate-01")

    asyncio.run(PlanningService(context, generator).run(films=2, runtime=110))
    with pytest.raises(Novel2ScriptError, match="候选方案已变化"):
        load_current_approved(context)
    assert source.exists()


def test_normalized_text_must_match_manifest_sha(tmp_path) -> None:
    context, generator, _ = _analyzed_project(tmp_path)
    normalized = context.paths.artifact("source", "normalized.txt")
    normalized.write_text("第一章 被直接篡改\n内容已经不同。", encoding="utf-8")

    with pytest.raises(Novel2ScriptError, match="manifest 不一致"):
        asyncio.run(AnalyzeService(context, generator).run())


def test_tampered_analysis_chunk_is_regenerated(tmp_path) -> None:
    context, generator, _ = _analyzed_project(tmp_path)
    chunk_path = next(
        path
        for path in context.paths.artifact("analysis", "chunks").glob("*.json")
        if not path.name.endswith(".meta.json")
    )
    chunk = read_model(chunk_path, ChapterAnalysis)
    chunk.summary = "被直接篡改的分块分析"
    write_model(chunk_path, chunk)
    calls_before = generator.calls.count("ChapterAnalysis")

    context.config.project.name = "触发上层重新归并"
    asyncio.run(AnalyzeService(context, generator).run())

    assert generator.calls.count("ChapterAnalysis") == calls_before + 1
    assert read_model(chunk_path, ChapterAnalysis).summary != "被直接篡改的分块分析"


def test_direct_approval_rejects_changed_plan_contract(tmp_path, monkeypatch) -> None:
    context, generator, _ = _analyzed_project(tmp_path)
    asyncio.run(PlanningService(context, generator).run(films=2, runtime=110))
    monkeypatch.setattr(artifact_loaders, "PLAN_FINGERPRINT_VERSION", "plan-v-next")

    with pytest.raises(Novel2ScriptError, match="候选方案不存在或已过期"):
        PlanningService(context).approve("candidate-01")


def test_voice_bible_force_regeneration_invalidates_full_and_scene_drafts(tmp_path) -> None:
    context, _ = _production_project(tmp_path)
    generator = ChangingVoiceGenerator()
    asyncio.run(VoiceBibleService(context, generator).run())
    asyncio.run(DraftService(context, generator).run(1))
    first_scene_calls = generator.calls.count("SceneDraft")

    asyncio.run(VoiceBibleService(context, generator).run(force=True))
    asyncio.run(DraftService(context, generator).run(1))

    assert generator.calls.count("SceneDraft") == first_scene_calls * 2


def test_review_cache_tracks_batching_and_quality_thresholds(tmp_path) -> None:
    context, generator = _production_project(tmp_path)
    asyncio.run(DraftService(context, generator).run(1))
    asyncio.run(ReviewService(context, generator).run(1))
    first_review_calls = generator.calls.count("ReviewResult")

    context.config.quality.min_runtime_ratio = 0.8
    with pytest.raises(Novel2ScriptError, match="审查报告不存在或已过期"):
        load_current_review(context, 1)
    asyncio.run(ReviewService(context, generator).run(1))
    # 确定性阈值只重建汇总报告，实际 Prompt 未变的模型批次应安全复用。
    assert generator.calls.count("ReviewResult") == first_review_calls

    _, draft, outline = load_current_review(context, 1)
    bible = load_current_bible(context)
    continuity = load_current_continuity(context)
    context.config.estimation.action_chars_per_second = 6.0
    expected = review_input_fingerprint(context, outline, draft, bible, None, continuity)
    assert not cache_is_current(
        context.paths.artifact("reviews", "film-01.json"),
        expected,
    )
    context.config.processing.reduce_batch_chars = 70_000
    expected = review_input_fingerprint(context, outline, draft, bible, None, continuity)
    assert not cache_is_current(
        context.paths.artifact("reviews", "film-01.json"),
        expected,
    )


def test_schema_and_artifact_content_are_part_of_cache_identity(tmp_path) -> None:
    class FirstOutput(BaseModel):
        value: str

    class SecondOutput(BaseModel):
        value: str
        reason: str = ""

    assert generation_fingerprint(FirstOutput, "输入") != generation_fingerprint(
        SecondOutput, "输入"
    )

    artifact = tmp_path / "artifact.json"
    expected = generation_fingerprint(FirstOutput, "输入")
    write_model(artifact, FirstOutput(value="初稿"))
    write_stamp(artifact, expected, "fake-model")
    assert cache_is_current(artifact, expected)

    write_model(artifact, FirstOutput(value="直接改写"))
    assert not cache_is_current(artifact, expected)
    refresh_stamp(artifact)
    assert cache_is_current(artifact, expected)


def test_scene_grounding_filters_unknown_block_references() -> None:
    allowed = SourceReference(chunk_id="CH0001-P001", description="场景卡依据")
    unknown = SourceReference(chunk_id="CH9999-P001", description="模型虚构")
    scene = SceneDraft.model_validate(
        {
            "scene_id": "F01-S001",
            "heading": "外景·渡口·晨",
            "summary": "林舟离开。",
            "estimated_minutes": 1,
            "source_refs": [unknown.model_dump()],
            "blocks": [
                {"kind": "action", "text": "林舟登船。", "source_refs": [unknown.model_dump()]},
                {
                    "kind": "dialogue",
                    "character": "林舟",
                    "text": "开船。",
                    "source_refs": [unknown.model_dump()],
                },
                {
                    "kind": "narration",
                    "text": "河湾镇渐远。",
                    "source_refs": [allowed.model_dump(), unknown.model_dump()],
                },
            ],
        }
    )

    enforce_scene_source_refs(scene, [allowed])

    assert scene.source_refs == [allowed]
    assert scene.blocks[0].source_refs == [allowed]
    assert scene.blocks[1].source_refs == []
    assert scene.blocks[2].source_refs == [allowed]


def test_scene_cache_persists_only_card_approved_references(tmp_path) -> None:
    context, _ = _production_project(tmp_path)
    outline, _ = load_current_outline(context, 1)
    allowed = SourceReference(chunk_id="CH0001-P001", description="场景卡依据")
    outline.scenes[0].source_refs = [allowed]
    outline_path = context.paths.artifact("outlines", "film-01.json")
    write_model(outline_path, outline)
    refresh_stamp(outline_path)
    ApprovalService(context).approve(1, "scene_cards")

    generator = UnknownSourceGenerator()
    asyncio.run(DraftService(context, generator).run(1))
    scene_path = context.paths.artifact("drafts", "film-01", "scenes", "F01-S001.json")
    stored = read_model(scene_path, SceneDraft)

    assert stored.source_refs == [allowed]
    assert stored.blocks[0].source_refs == [allowed]
    assert stored.blocks[1].source_refs == []


def _analyzed_project(tmp_path):
    source = tmp_path / "原著.txt"
    source.write_text(
        "第一章 出发\n林舟离开故乡。\n\n第二章 归来\n林舟带着真相回来。",
        encoding="utf-8",
    )
    context = initialize_project(tmp_path / "缓存项目", "缓存项目")
    generator = FakeGenerator()
    IngestService(context).run(source)
    asyncio.run(AnalyzeService(context, generator).run())
    return context, generator, source


def _production_project(tmp_path):
    context, generator, _ = _analyzed_project(tmp_path)
    asyncio.run(PlanningService(context, generator).run(films=2, runtime=110))
    PlanningService(context).approve("candidate-01")
    asyncio.run(OutlineService(context, generator).run())
    for film_number in (1, 2):
        ApprovalService(context).approve(film_number, "treatment")
        ApprovalService(context).approve(film_number, "scene_cards")
    asyncio.run(ContinuityService(context, generator).run())
    return context, generator


class ChangingVoiceGenerator(FakeGenerator):
    """第二次生成时改变真实进入逐场 Prompt 的人物语言规则。"""

    async def generate[OutputT: BaseModel](
        self,
        output_type: type[OutputT],
        *,
        system: str,
        prompt: str,
        creative: bool = False,
    ) -> OutputT:
        result = await super().generate(
            output_type,
            system=system,
            prompt=prompt,
            creative=creative,
        )
        if output_type is VoiceBibleResult and self.calls.count("VoiceBibleResult") > 1:
            result.profiles[0].rhythm = "长短句交替，回避问题时突然停顿。"
        return result


class UnknownSourceGenerator(FakeGenerator):
    """故意让逐场模型在根和正文块中虚构原著分块。"""

    async def generate[OutputT: BaseModel](
        self,
        output_type: type[OutputT],
        *,
        system: str,
        prompt: str,
        creative: bool = False,
    ) -> OutputT:
        result = await super().generate(
            output_type,
            system=system,
            prompt=prompt,
            creative=creative,
        )
        if output_type is SceneDraft:
            unknown = SourceReference(chunk_id="CH9999-P001", description="模型虚构")
            result.source_refs = [unknown]
            for block in result.blocks:
                if hasattr(block, "source_refs"):
                    block.source_refs = [unknown]
        return result
