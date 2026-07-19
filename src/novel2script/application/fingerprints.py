"""集中声明模型产物的真实输入依赖和缓存版本。"""

from novel2script.domain.adaptation import (
    AdaptationCandidateList,
    AdaptationPlan,
    ApprovedPlan,
    FilmOutline,
    FilmTreatment,
    SceneCard,
    SceneCardList,
    SeriesContinuityBible,
)
from novel2script.domain.quality import VoiceBible, VoiceBibleResult
from novel2script.domain.screenplay import (
    FilmDraft,
    ReviewReport,
    ReviewResult,
    RevisedScene,
    SceneDraft,
)
from novel2script.domain.source import SourceManifest
from novel2script.domain.story import ChapterAnalysis, StoryBible
from novel2script.infrastructure.cache import generation_fingerprint
from novel2script.infrastructure.project import ProjectContext
from novel2script.prompts.screenplay import DRAFT_PROMPT_VERSION, REVISION_PROMPT_VERSION

ANALYSIS_FINGERPRINT_VERSION = "analysis-v3-source-schema"
PLAN_FINGERPRINT_VERSION = "plan-v2-source-chain"
OUTLINE_FINGERPRINT_VERSION = "outline-v2-schema"
CONTINUITY_FINGERPRINT_VERSION = "continuity-v2-schema"
VOICE_FINGERPRINT_VERSION = "voice-bible-v2-schema"
REVIEW_FINGERPRINT_VERSION = "review-v3-batches-quality-boundary"
REVISION_RECOVERY_VERSION = "revision-recovery-v1"


def analysis_input_fingerprint(
    context: ProjectContext,
    manifest: SourceManifest,
) -> str:
    """故事圣经依赖原著内容、切分/归并参数、项目标题和两级输出 Schema。"""

    processing = context.config.processing
    return generation_fingerprint(
        (ChapterAnalysis, StoryBible),
        ANALYSIS_FINGERPRINT_VERSION,
        manifest.sha256,
        {
            "chunk_chars": processing.chunk_chars,
            "chunk_overlap_chars": processing.chunk_overlap_chars,
            "reduce_batch_chars": processing.reduce_batch_chars,
            "chapter_pattern": processing.chapter_pattern,
        },
        context.config.project.name,
        context.config.model,
    )


def plan_input_fingerprint(
    context: ProjectContext,
    bible: StoryBible,
    bible_input_fingerprint: str,
    selected_films: int | str,
    target_runtime: int,
) -> str:
    """候选方案覆盖传入 plan_prompt 的全部业务参数和组装字段。"""

    return generation_fingerprint(
        (AdaptationCandidateList, AdaptationPlan),
        PLAN_FINGERPRINT_VERSION,
        bible,
        bible_input_fingerprint,
        selected_films,
        target_runtime,
        context.config.adaptation,
        context.config.project.name,
        context.config.model,
    )


def outline_generation_fingerprint(
    context: ProjectContext,
    bible: StoryBible,
    approved: ApprovedPlan,
    film_number: int,
    previous_treatments: list[FilmTreatment],
) -> str:
    """Treatment 与场景卡作为一个两级生成单元共同失效。"""

    return generation_fingerprint(
        (FilmTreatment, SceneCardList, FilmOutline),
        OUTLINE_FINGERPRINT_VERSION,
        bible,
        approved,
        film_number,
        previous_treatments,
        context.config.adaptation.structure,
        context.config.model,
    )


def continuity_input_fingerprint(
    context: ProjectContext,
    bible: StoryBible,
    approved: ApprovedPlan,
    treatments: list[FilmTreatment],
) -> str:
    return generation_fingerprint(
        SeriesContinuityBible,
        CONTINUITY_FINGERPRINT_VERSION,
        bible,
        approved,
        treatments,
        context.config.model,
    )


def voice_input_fingerprint(
    context: ProjectContext,
    bible: StoryBible,
    outlines: list[FilmOutline],
) -> str:
    return generation_fingerprint(
        (VoiceBibleResult, VoiceBible),
        VOICE_FINGERPRINT_VERSION,
        bible,
        outlines,
        context.config.model,
    )


def draft_input_fingerprint(
    context: ProjectContext,
    outline: FilmOutline,
    bible: StoryBible,
    continuity: SeriesContinuityBible | None,
    voice_bible: VoiceBible | None,
) -> str:
    return generation_fingerprint(
        (SceneDraft, FilmDraft),
        DRAFT_PROMPT_VERSION,
        outline,
        bible,
        continuity,
        voice_bible,
        context.config.model,
    )


def scene_draft_input_fingerprint(
    context: ProjectContext,
    outline: FilmOutline,
    card: SceneCard,
    story_context: dict[str, object],
    previous_summary: str,
    next_card: SceneCard | None,
) -> str:
    """逐场缓存逐项绑定 draft_scene_prompt 的全部实参。"""

    return generation_fingerprint(
        SceneDraft,
        DRAFT_PROMPT_VERSION,
        outline,
        card,
        story_context,
        previous_summary,
        next_card,
        context.config.model,
    )


def revision_recovery_fingerprint(
    context: ProjectContext,
    scene: SceneDraft,
    card: SceneCard,
) -> str:
    """恢复中断修订时仍绑定 Prompt、Schema、模型、场景和场景卡。"""

    return generation_fingerprint(
        RevisedScene,
        REVISION_PROMPT_VERSION,
        REVISION_RECOVERY_VERSION,
        scene,
        card,
        context.config.model,
    )


def review_generation_fingerprint(
    context: ProjectContext,
    outline: FilmOutline,
    draft: FilmDraft,
    bible: StoryBible,
    previous_draft: FilmDraft | None = None,
    continuity: SeriesContinuityBible | None = None,
) -> str:
    """审查同时绑定批次边界、确定性阈值和跨部边界输入。"""

    quality = context.config.quality
    return generation_fingerprint(
        (ReviewResult, ReviewReport),
        REVIEW_FINGERPRINT_VERSION,
        outline,
        draft,
        bible,
        previous_draft,
        continuity,
        {
            "reduce_batch_chars": context.config.processing.reduce_batch_chars,
            "min_runtime_ratio": quality.min_runtime_ratio,
            "max_runtime_ratio": quality.max_runtime_ratio,
        },
        context.config.estimation,
        context.config.model,
    )
