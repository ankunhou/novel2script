"""构造可复算的 7f3caa0 三部曲核心缓存夹具。"""

from copy import deepcopy
from datetime import UTC, datetime
from pathlib import Path

from novel2script.application.analyze import AnalyzeService, load_source_chunks
from novel2script.application.approval import ApprovalService
from novel2script.application.cache_migration_legacy import (
    LEGACY_DRAFT_PROMPT_VERSION,
    legacy_fingerprint,
)
from novel2script.application.ingest import IngestService
from novel2script.domain.adaptation import (
    AdaptationCandidate,
    ApprovedPlan,
    FilmOutline,
    FilmTreatment,
    SceneCardList,
    SeriesContinuityBible,
)
from novel2script.domain.approval import StageApproval
from novel2script.domain.continuity import SceneContinuity, StateChange
from novel2script.domain.quality import CharacterVoiceProfile, VoiceBible
from novel2script.domain.screenplay import FilmDraft, SceneDraft
from novel2script.domain.story import StoryBible
from novel2script.infrastructure.json_store import write_json, write_model
from novel2script.infrastructure.project import ProjectContext, initialize_project
from tests.cache_migration_fixture_io import (
    write_excluded_artifacts,
    write_legacy_stamp,
)
from tests.fakes import FakeGenerator


def legacy_trilogy(tmp_path: Path) -> ProjectContext:
    return _legacy_project(tmp_path, 3)


def legacy_single(tmp_path: Path) -> ProjectContext:
    return _legacy_project(tmp_path, 1)


def _legacy_project(tmp_path: Path, film_count: int) -> ProjectContext:
    root = tmp_path / "旧三部曲"
    source = tmp_path / "原著.txt"
    source.write_text("第一章 出发\n林舟离乡。\n第二章 归来\n林舟归来。", encoding="utf-8")
    context = initialize_project(root, "试验小说")
    manifest = IngestService(context).run(source)
    bible = StoryBible.model_validate(FakeGenerator._story_bible())
    AnalyzeService._assign_stable_ids(bible)
    chunk_id = load_source_chunks(context)[0].chunk_id
    for reference in [ref for item in bible.characters for ref in item.source_refs] + [
        ref for item in bible.timeline for ref in item.source_refs
    ]:
        reference.chunk_id = chunk_id
    bible_path = context.paths.artifact("analysis", "story_bible.json")
    write_model(bible_path, bible)
    write_legacy_stamp(
        context,
        bible_path,
        legacy_fingerprint(
            manifest.sha256,
            context.config.processing,
            context.config.model,
        ),
    )

    plan_raw, candidate = _plan_data(context, film_count)
    plan_path = context.paths.artifact("plans", "candidates.json")
    write_json(plan_path, plan_raw)
    write_legacy_stamp(
        context,
        plan_path,
        legacy_fingerprint(bible, film_count, 110, context.config.model),
    )
    approved = ApprovedPlan(
        approved_at=datetime.now(UTC),
        candidate=candidate,
        target_runtime_minutes=110,
    )
    approved_path = context.paths.artifact("plans", "approved.json")
    write_model(approved_path, approved)
    write_legacy_stamp(context, approved_path, legacy_fingerprint(plan_raw))

    outlines = _outlines(context, bible, approved)
    continuity = _continuity(context, bible, approved, outlines) if film_count > 1 else None
    _voice(context, bible, outlines)
    _drafts(context, bible, outlines, continuity)
    write_excluded_artifacts(context)
    return context


def _plan_data(
    context: ProjectContext,
    film_count: int,
) -> tuple[dict[str, object], AdaptationCandidate]:
    raw = deepcopy(FakeGenerator._candidate_list())
    candidate_raw = raw["candidates"][0]
    films = candidate_raw["films"]
    while len(films) < film_count:
        films.append(deepcopy(films[-1]))
    del films[film_count:]
    for number, film in enumerate(films, start=1):
        film["film_number"] = number
        film["working_title"] = f"归途{number}"
    candidate_raw["film_count"] = film_count
    candidate = AdaptationCandidate.model_validate(candidate_raw)
    return (
        {
            "project_title": context.config.project.name,
            "target_runtime_minutes": 110,
            "generated_at": datetime.now(UTC).isoformat().replace("+00:00", "Z"),
            "recommended_candidate_id": candidate.candidate_id,
            "recommendation_reason": raw["recommendation_reason"],
            "candidates": [candidate.model_dump(mode="json")],
        },
        candidate,
    )


def _outlines(
    context: ProjectContext,
    bible: StoryBible,
    approved: ApprovedPlan,
) -> list[FilmOutline]:
    outlines: list[FilmOutline] = []
    previous: list[FilmTreatment] = []
    for number in range(1, approved.candidate.film_count + 1):
        treatment_raw = deepcopy(FakeGenerator._treatment())
        treatment_raw["film_number"] = number
        treatment_raw["title"] = f"归途{number}"
        treatment = FilmTreatment.model_validate(treatment_raw)
        cards_raw = deepcopy(FakeGenerator._scene_cards())
        for ordinal, card in enumerate(cards_raw["scenes"], start=1):
            card["scene_id"] = f"F{number:02d}-S{ordinal:03d}"
            card["heading"] = f"外景·河湾镇·第{number}部场景{ordinal}"
        cards = SceneCardList.model_validate(cards_raw)
        outline = FilmOutline(treatment=treatment, scenes=cards.scenes)
        path = context.paths.artifact("outlines", f"film-{number:02d}.json")
        write_model(path, outline)
        write_legacy_stamp(
            context,
            path,
            legacy_fingerprint(
                bible,
                approved,
                number,
                previous,
                context.config.model,
            ),
        )
        outlines.append(outline)
        previous.append(treatment)
        for stage in ("treatment", "scene_cards"):
            approval = StageApproval(
                film_number=number,
                stage=stage,
                approved_at=datetime.now(UTC),
                artifact_fingerprint=ApprovalService._fingerprint(outline, stage),
            )
            write_model(
                context.paths.artifact("approvals", f"film-{number:02d}.{stage}.json"),
                approval,
            )
    return outlines


def _continuity(
    context: ProjectContext,
    bible: StoryBible,
    approved: ApprovedPlan,
    outlines: list[FilmOutline],
) -> SeriesContinuityBible:
    continuity = SeriesContinuityBible(
        series_title="归途三部曲",
        global_arc="林舟寻找真相。",
        films=[
            {
                "film_number": number,
                "opening_state": "启程",
                "ending_state": "继续前行",
            }
            for number in range(1, len(outlines) + 1)
        ],
    )
    path = context.paths.artifact("outlines", "series_continuity.json")
    write_model(path, continuity)
    write_legacy_stamp(
        context,
        path,
        legacy_fingerprint(
            bible,
            approved,
            [item.treatment for item in outlines],
            context.config.model,
        ),
    )
    return continuity


def _voice(
    context: ProjectContext,
    bible: StoryBible,
    outlines: list[FilmOutline],
) -> VoiceBible:
    voice = VoiceBible(
        generated_at=datetime.now(UTC),
        profiles=[
            CharacterVoiceProfile(
                character="林舟",
                rhythm="短句",
                vocabulary=["真相"],
                subtext_strategy="克制",
                emotional_leak="停顿",
            )
        ],
    )
    path = context.paths.artifact("analysis", "voice_bible.json")
    write_model(path, voice)
    write_legacy_stamp(
        context,
        path,
        legacy_fingerprint("voice-bible-v1", bible, outlines, context.config.model),
    )
    return voice


def _drafts(
    context: ProjectContext,
    bible: StoryBible,
    outlines: list[FilmOutline],
    continuity: SeriesContinuityBible | None,
) -> None:
    for number, outline in enumerate(outlines, start=1):
        scenes: list[SceneDraft] = []
        for card in outline.scenes:
            raw = deepcopy(FakeGenerator._scene_draft())
            raw["scene_id"] = card.scene_id
            raw["heading"] = card.heading
            scene = SceneDraft.model_validate(raw)
            scene.source_refs = card.source_refs
            scenes.append(scene)
        scenes[0].continuity = SceneContinuity(
            changes=[
                StateChange(
                    subject="林舟",
                    field="knowledge",
                    after="知道真相",
                    evidence_block=0,
                )
            ]
        )
        draft = FilmDraft(
            film_number=number,
            title=outline.treatment.title,
            generated_at=datetime.now(UTC),
            scenes=scenes,
        )
        raw_draft = draft.model_dump(mode="json", exclude_none=True)
        if number == 1:
            raw_draft["scenes"][0]["continuity"]["changes"][0]["evidence_block"] = 99
        path = context.paths.artifact("drafts", f"film-{number:02d}.json")
        write_json(path, raw_draft)
        write_legacy_stamp(
            context,
            path,
            legacy_fingerprint(
                LEGACY_DRAFT_PROMPT_VERSION,
                outline,
                bible,
                continuity,
                context.config.model,
            ),
        )
        scene_root = context.paths.artifact("drafts", f"film-{number:02d}", "scenes")
        for scene in scenes:
            write_model(scene_root / f"{scene.scene_id}.json", scene)
            write_json(scene_root / f"{scene.scene_id}.json.meta.json", {"legacy": True})
        revision = context.paths.artifact(
            "drafts", f"film-{number:02d}", "revisions", scenes[0].scene_id, "old.json"
        )
        write_json(revision, {"legacy_invalid_revision": True})
