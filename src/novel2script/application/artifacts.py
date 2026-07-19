"""加载并验证当前依赖链上的权威产物。"""

from novel2script.application.fingerprints import (
    PLAN_FINGERPRINT_VERSION,
    analysis_input_fingerprint,
    continuity_input_fingerprint,
    draft_input_fingerprint,
    outline_generation_fingerprint,
    review_generation_fingerprint,
    voice_input_fingerprint,
)
from novel2script.domain.adaptation import (
    AdaptationCandidateList,
    AdaptationPlan,
    ApprovedPlan,
    FilmOutline,
    FilmTreatment,
    SeriesContinuityBible,
)
from novel2script.domain.quality import VoiceBible
from novel2script.domain.screenplay import FilmDraft, ReviewReport
from novel2script.domain.source import SourceManifest
from novel2script.domain.story import StoryBible
from novel2script.errors import Novel2ScriptError
from novel2script.infrastructure.cache import (
    cache_dependencies_are_current,
    cache_is_current,
    fingerprint,
    schema_fingerprint,
)
from novel2script.infrastructure.json_store import read_model
from novel2script.infrastructure.project import ProjectContext
from novel2script.infrastructure.text import sha256_text, split_chapters


def load_current_source(context: ProjectContext) -> tuple[SourceManifest, str]:
    """读取规范化原著，并确认其内容仍与 manifest 的 SHA-256 一致。"""

    manifest = read_model(
        context.paths.artifact("source", "manifest.json"),
        SourceManifest,
    )
    root = context.paths.root.resolve()
    text_path = (root / manifest.normalized_path).resolve()
    try:
        text_path.relative_to(root)
    except ValueError as error:
        raise Novel2ScriptError("原著 manifest 的规范化文本路径越出了项目目录。") from error
    if not text_path.is_file():
        raise Novel2ScriptError("规范化原著不存在，请重新运行 n2s ingest。")
    try:
        text = text_path.read_text(encoding="utf-8")
    except (OSError, UnicodeError) as error:
        raise Novel2ScriptError("规范化原著无法按 UTF-8 读取，请重新运行 n2s ingest。") from error
    if sha256_text(text) != manifest.sha256:
        raise Novel2ScriptError("规范化原著内容与 manifest 不一致，请重新运行 n2s ingest --force。")
    if manifest.total_chars != len(text):
        raise Novel2ScriptError(
            "原著 manifest 的字符统计与规范化原文不一致，请重新运行 n2s ingest --force。"
        )
    expected_chapters = split_chapters(
        text,
        context.config.processing.chapter_pattern,
    )
    if manifest.chapters != expected_chapters:
        raise Novel2ScriptError(
            "原著 manifest 的章节索引与当前原文或章节规则不一致，请重新运行 n2s ingest --force。"
        )
    return manifest, text


def load_current_bible(context: ProjectContext) -> StoryBible:
    """确保故事圣经来自当前规范化原著和分析配置。"""

    manifest, _ = load_current_source(context)
    path = context.paths.artifact("analysis", "story_bible.json")
    expected = analysis_input_fingerprint(context, manifest)
    if not cache_is_current(path, expected):
        raise Novel2ScriptError("故事圣经不存在或已过期，请重新运行 n2s analyze。")
    return read_model(path, StoryBible)


def current_bible_input_fingerprint(context: ProjectContext) -> str:
    """返回当前原著和分析配置共同形成的故事圣经谱系指纹。"""

    manifest, _ = load_current_source(context)
    return analysis_input_fingerprint(context, manifest)


def planning_dependencies(
    context: ProjectContext,
    bible: StoryBible,
    selected_films: int | str,
    target_runtime: int,
) -> dict[str, str]:
    """保存计划产物可独立复核的具名上游依赖。"""

    return {
        "story_bible": fingerprint(bible),
        "story_bible_input": current_bible_input_fingerprint(context),
        "planning_environment": fingerprint(
            context.config.project.name,
            context.config.adaptation,
            context.config.model,
        ),
        "planning_request": fingerprint(selected_films, target_runtime),
        "plan_output_schema": schema_fingerprint(AdaptationCandidateList, AdaptationPlan),
        "plan_fingerprint_version": fingerprint(PLAN_FINGERPRINT_VERSION),
    }


def load_current_plan(context: ProjectContext) -> tuple[AdaptationPlan, StoryBible]:
    """确保候选方案依赖当前故事圣经，而非仅仅文件仍存在。"""

    bible = load_current_bible(context)
    path = context.paths.artifact("plans", "candidates.json")
    if not path.is_file():
        raise Novel2ScriptError("候选方案不存在或已过期，请重新运行 n2s plan。")
    plan = read_model(path, AdaptationPlan)
    expected_dependencies = planning_dependencies(
        context,
        bible,
        plan.requested_films,
        plan.target_runtime_minutes,
    )
    if not cache_dependencies_are_current(path, expected_dependencies):
        raise Novel2ScriptError("候选方案不存在或已过期，请重新运行 n2s plan。")
    return plan, bible


def load_current_approved(
    context: ProjectContext,
) -> tuple[ApprovedPlan, StoryBible]:
    """确保人工批准对应当前候选方案。"""

    plan, bible = load_current_plan(context)
    approved_path = context.paths.artifact("plans", "approved.json")
    approved = read_model(approved_path, ApprovedPlan)
    if not cache_is_current(approved_path, fingerprint(plan)):
        raise Novel2ScriptError("候选方案已变化，请重新运行 n2s approve 明确批准。")
    return approved, bible


def load_current_outline(
    context: ProjectContext,
    film_number: int,
) -> tuple[FilmOutline, StoryBible]:
    """确保电影大纲来自当前故事圣经和批准方案。"""

    approved, bible = load_current_approved(context)
    previous: list[FilmTreatment] = []
    target: FilmOutline | None = None
    for number in range(1, film_number + 1):
        path = context.paths.artifact("outlines", f"film-{number:02d}.json")
        expected = outline_input_fingerprint(context, bible, approved, number, previous)
        if not cache_is_current(path, expected):
            raise Novel2ScriptError(
                f"第 {number} 部电影大纲不存在或已过期，请重新运行 n2s outline。"
            )
        target = read_model(path, FilmOutline)
        previous.append(target.treatment)
    if target is None:
        raise Novel2ScriptError("电影编号必须大于零。")
    return target, bible


def outline_input_fingerprint(
    context: ProjectContext,
    bible: StoryBible,
    approved: ApprovedPlan,
    film_number: int,
    previous_treatments: list[FilmTreatment],
) -> str:
    """统一计算电影大纲对前部 Treatment 的链式依赖。"""

    return outline_generation_fingerprint(
        context,
        bible,
        approved,
        film_number,
        previous_treatments,
    )


def load_current_continuity(context: ProjectContext) -> SeriesContinuityBible:
    """确保系列连续性圣经覆盖当前全部电影大纲。"""

    approved, bible = load_current_approved(context)
    outlines = [
        load_current_outline(context, number)[0]
        for number in range(1, approved.candidate.film_count + 1)
    ]
    path = context.paths.artifact("outlines", "series_continuity.json")
    expected = continuity_input_fingerprint(
        context,
        bible,
        approved,
        [outline.treatment for outline in outlines],
    )
    if not cache_is_current(path, expected):
        raise Novel2ScriptError("系列连续性圣经不存在或已过期，请运行 n2s continuity。")
    return read_model(path, SeriesContinuityBible)


def load_optional_current_voice_bible(context: ProjectContext) -> VoiceBible | None:
    """不存在时允许继续；一旦存在，就必须匹配当前圣经和全部大纲。"""

    path = context.paths.artifact("analysis", "voice_bible.json")
    if not path.exists():
        return None
    approved, bible = load_current_approved(context)
    outlines = [
        load_current_outline(context, number)[0]
        for number in range(1, approved.candidate.film_count + 1)
    ]
    expected = voice_input_fingerprint(context, bible, outlines)
    if not cache_is_current(path, expected):
        raise Novel2ScriptError("人物语言档案已过期，请重新运行 n2s voice-bible。")
    return read_model(path, VoiceBible)


def load_current_draft(
    context: ProjectContext,
    film_number: int,
) -> tuple[FilmDraft, FilmOutline, StoryBible]:
    """确保汇总剧本对应当前电影大纲。"""

    outline, bible = load_current_outline(context, film_number)
    approved, _ = load_current_approved(context)
    continuity = load_current_continuity(context) if approved.candidate.film_count > 1 else None
    voice_bible = load_optional_current_voice_bible(context)
    path = context.paths.artifact("drafts", f"film-{film_number:02d}.json")
    expected = draft_input_fingerprint(
        context,
        outline,
        bible,
        continuity,
        voice_bible,
    )
    if not cache_is_current(path, expected):
        raise Novel2ScriptError(f"第 {film_number} 部剧本不存在或已过期，请重新运行 n2s draft。")
    return read_model(path, FilmDraft), outline, bible


def load_current_review(
    context: ProjectContext,
    film_number: int,
) -> tuple[ReviewReport, FilmDraft, FilmOutline]:
    """确保审查报告针对当前剧本版本。"""

    draft, outline, bible = load_current_draft(context, film_number)
    approved, _ = load_current_approved(context)
    previous_draft = load_current_draft(context, film_number - 1)[0] if film_number > 1 else None
    continuity = load_current_continuity(context) if approved.candidate.film_count > 1 else None
    path = context.paths.artifact("reviews", f"film-{film_number:02d}.json")
    expected = review_input_fingerprint(
        context,
        outline,
        draft,
        bible,
        previous_draft,
        continuity,
    )
    if not cache_is_current(path, expected):
        raise Novel2ScriptError(
            f"第 {film_number} 部审查报告不存在或已过期，请重新运行 n2s review。"
        )
    return read_model(path, ReviewReport), draft, outline


def review_input_fingerprint(
    context: ProjectContext,
    outline: FilmOutline,
    draft: FilmDraft,
    bible: StoryBible,
    previous_draft: FilmDraft | None = None,
    continuity: SeriesContinuityBible | None = None,
) -> str:
    """供审查生成与当前性加载共同使用，避免两处依赖列表漂移。"""

    return review_generation_fingerprint(
        context,
        outline,
        draft,
        bible,
        previous_draft,
        continuity,
    )
