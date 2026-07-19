"""读取、复算并预检 7f3caa0 核心缓存链。"""

import json
from pathlib import Path

from novel2script.application.artifacts import load_current_source
from novel2script.application.cache_migration_legacy import (
    LEGACY_DRAFT_PROMPT_VERSION,
    infer_requested_films,
    legacy_fingerprint,
    read_json_object,
    read_legacy_stamp,
    validate_legacy_stamp,
)
from novel2script.application.cache_migration_plan import (
    PreparedCoreMigration,
    build_artifacts,
    compile_preparation,
)
from novel2script.application.cache_migration_validation import (
    relative_path,
    repair_draft_evidence,
    validate_core_chain,
)
from novel2script.domain.adaptation import (
    AdaptationPlan,
    ApprovedPlan,
    FilmOutline,
    FilmTreatment,
    SeriesContinuityBible,
)
from novel2script.domain.cache_migration import MigrationRepair
from novel2script.domain.quality import VoiceBible
from novel2script.domain.screenplay import FilmDraft
from novel2script.domain.story import StoryBible
from novel2script.errors import Novel2ScriptError
from novel2script.infrastructure.project import ProjectContext

EXCLUDED_CATEGORIES = ["reviews", "quality", "per-scene-cache"]


def prepare_core_migration(context: ProjectContext) -> PreparedCoreMigration:
    """全量预检；此函数严格只读。"""

    manifest, _ = load_current_source(context)
    bible_path = context.paths.artifact("analysis", "story_bible.json")
    bible_raw, bible_text = _raw(bible_path)
    bible = StoryBible.model_validate(bible_raw)
    old_bible = legacy_fingerprint(
        manifest.sha256,
        context.config.processing,
        context.config.model,
    )
    validate_legacy_stamp(context, bible_path, old_bible)

    plan_path = context.paths.artifact("plans", "candidates.json")
    plan_raw, plan_text = _raw(plan_path)
    if "requested_films" in plan_raw:
        raise Novel2ScriptError("candidates 已含 requested_films，不是可迁移的旧核心缓存。")
    plan_stamp = read_legacy_stamp(context, plan_path)
    runtime = plan_raw.get("target_runtime_minutes")
    if type(runtime) is not int:
        raise Novel2ScriptError("旧 candidates 缺少有效的 target_runtime_minutes。")
    requested = infer_requested_films(
        context,
        bible,
        runtime,
        plan_stamp.input_fingerprint,
    )
    old_plan = legacy_fingerprint(bible, requested, runtime, context.config.model)
    validate_legacy_stamp(context, plan_path, old_plan)
    migrated_plan_raw = dict(plan_raw)
    migrated_plan_raw["requested_films"] = requested
    plan = AdaptationPlan.model_validate(migrated_plan_raw)

    approved_path = context.paths.artifact("plans", "approved.json")
    approved_raw, approved_text = _raw(approved_path)
    approved = ApprovedPlan.model_validate(approved_raw)
    old_approved = legacy_fingerprint(plan_raw)
    validate_legacy_stamp(context, approved_path, old_approved)
    film_count = approved.candidate.film_count

    outlines: list[FilmOutline] = []
    outline_data: list[tuple[Path, str, str]] = []
    previous: list[FilmTreatment] = []
    for number in range(1, film_count + 1):
        path = context.paths.artifact("outlines", f"film-{number:02d}.json")
        raw, text = _raw(path)
        outline = FilmOutline.model_validate(raw)
        old_input = legacy_fingerprint(
            bible,
            approved,
            number,
            previous,
            context.config.model,
        )
        validate_legacy_stamp(context, path, old_input)
        outlines.append(outline)
        outline_data.append((path, text, old_input))
        previous.append(outline.treatment)

    continuity: SeriesContinuityBible | None = None
    continuity_data: tuple[Path, str, str] | None = None
    if film_count > 1:
        continuity_path = context.paths.artifact("outlines", "series_continuity.json")
        continuity_raw, continuity_text = _raw(continuity_path)
        continuity = SeriesContinuityBible.model_validate(continuity_raw)
        old_continuity = legacy_fingerprint(
            bible,
            approved,
            [outline.treatment for outline in outlines],
            context.config.model,
        )
        validate_legacy_stamp(context, continuity_path, old_continuity)
        continuity_data = (continuity_path, continuity_text, old_continuity)

    voice_path = context.paths.artifact("analysis", "voice_bible.json")
    voice_raw, voice_text = _raw(voice_path)
    voice_bible = VoiceBible.model_validate(voice_raw)
    old_voice = legacy_fingerprint(
        "voice-bible-v1",
        bible,
        outlines,
        context.config.model,
    )
    validate_legacy_stamp(context, voice_path, old_voice)

    drafts: list[FilmDraft] = []
    draft_data: list[tuple[Path, str, str, str]] = []
    repairs: list[MigrationRepair] = []
    for number, outline in enumerate(outlines, start=1):
        path = context.paths.artifact("drafts", f"film-{number:02d}.json")
        raw, text = _raw(path)
        repaired, found = repair_draft_evidence(raw, relative_path(context, path))
        draft = FilmDraft.model_validate(repaired)
        old_input = legacy_fingerprint(
            LEGACY_DRAFT_PROMPT_VERSION,
            outline,
            bible,
            continuity,
            context.config.model,
        )
        validate_legacy_stamp(context, path, old_input)
        drafts.append(draft)
        repairs.extend(found)
        draft_data.append((path, text, _json_text(repaired), old_input))

    warnings = validate_core_chain(
        context,
        bible,
        plan,
        approved,
        outlines,
        continuity,
        voice_bible,
        drafts,
    )
    artifacts = build_artifacts(
        context,
        manifest,
        bible,
        (bible_path, bible_text, old_bible),
        plan,
        (plan_path, plan_text, _json_text(migrated_plan_raw), old_plan),
        approved,
        (approved_path, approved_text, old_approved),
        outlines,
        outline_data,
        continuity,
        continuity_data,
        voice_bible,
        (voice_path, voice_text, old_voice),
        drafts,
        draft_data,
        requested,
    )
    return compile_preparation(context, requested, artifacts, repairs, warnings, drafts)


def _raw(path: Path) -> tuple[dict[str, object], str]:
    raw = read_json_object(path)
    try:
        with path.open("r", encoding="utf-8", newline="") as stream:
            text = stream.read()
    except (OSError, UnicodeError) as error:
        raise Novel2ScriptError(f"无法读取旧产物原文：{path}") from error
    return raw, text


def _json_text(value: object) -> str:
    return json.dumps(value, ensure_ascii=False, indent=2) + "\n"
