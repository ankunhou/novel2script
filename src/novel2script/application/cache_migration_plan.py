"""把已验证的旧核心链编译为可执行迁移计划。"""

import hashlib
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from novel2script.application.artifacts import planning_dependencies
from novel2script.application.cache_migration_validation import relative_path
from novel2script.application.fingerprints import (
    analysis_input_fingerprint,
    continuity_input_fingerprint,
    draft_input_fingerprint,
    outline_generation_fingerprint,
    plan_input_fingerprint,
    voice_input_fingerprint,
)
from novel2script.domain.adaptation import (
    AdaptationPlan,
    ApprovedPlan,
    FilmOutline,
    FilmTreatment,
    SeriesContinuityBible,
)
from novel2script.domain.cache_migration import (
    MigrationArtifactRecord,
    MigrationDirectoryMove,
    MigrationRepair,
)
from novel2script.domain.quality import VoiceBible
from novel2script.domain.screenplay import FilmDraft
from novel2script.domain.source import SourceManifest
from novel2script.domain.story import StoryBible
from novel2script.errors import Novel2ScriptError
from novel2script.infrastructure.cache import artifact_fingerprint, fingerprint, stamp_path
from novel2script.infrastructure.project import ProjectContext


@dataclass(frozen=True, slots=True)
class PreparedArtifact:
    path: Path
    model_name: str
    original_text: str
    migrated_text: str
    legacy_stamp_text: str
    legacy_input: str
    current_input: str
    dependencies: dict[str, str]


@dataclass(frozen=True, slots=True)
class PreparedCoreMigration:
    migration_id: str
    requested_films: int | Literal["auto"]
    film_count: int
    artifacts: list[PreparedArtifact]
    records: list[MigrationArtifactRecord]
    repairs: list[MigrationRepair]
    warnings: list[str]
    directory_moves: list[MigrationDirectoryMove]
    drafts: list[FilmDraft]


def build_artifacts(
    context: ProjectContext,
    manifest: SourceManifest,
    bible: StoryBible,
    bible_data: tuple[Path, str, str],
    plan: AdaptationPlan,
    plan_data: tuple[Path, str, str, str],
    approved: ApprovedPlan,
    approved_data: tuple[Path, str, str],
    outlines: list[FilmOutline],
    outline_data: list[tuple[Path, str, str]],
    continuity: SeriesContinuityBible | None,
    continuity_data: tuple[Path, str, str] | None,
    voice: VoiceBible,
    voice_data: tuple[Path, str, str],
    drafts: list[FilmDraft],
    draft_data: list[tuple[Path, str, str, str]],
    requested: int | Literal["auto"],
) -> list[PreparedArtifact]:
    """按已批准电影数量计算全部核心产物的新指纹。"""

    bible_current = analysis_input_fingerprint(context, manifest)
    artifacts = [_unchanged(bible_data, bible, bible_current)]
    plan_current = plan_input_fingerprint(
        context, bible, bible_current, requested, plan.target_runtime_minutes
    )
    artifacts.append(
        _changed(
            plan_data,
            plan,
            plan_current,
            planning_dependencies(context, bible, requested, plan.target_runtime_minutes),
        )
    )
    artifacts.append(_unchanged(approved_data, approved, fingerprint(plan)))
    previous: list[FilmTreatment] = []
    for outline, data in zip(outlines, outline_data, strict=True):
        current = outline_generation_fingerprint(
            context, bible, approved, outline.treatment.film_number, previous
        )
        artifacts.append(_unchanged(data, outline, current))
        previous.append(outline.treatment)
    if continuity is not None and continuity_data is not None:
        current_continuity = continuity_input_fingerprint(
            context, bible, approved, [item.treatment for item in outlines]
        )
        artifacts.append(_unchanged(continuity_data, continuity, current_continuity))
    artifacts.append(
        _unchanged(voice_data, voice, voice_input_fingerprint(context, bible, outlines))
    )
    for draft, outline, draft_payload in zip(drafts, outlines, draft_data, strict=True):
        current = draft_input_fingerprint(context, outline, bible, continuity, voice)
        artifacts.append(_changed(draft_payload, draft, current))
    return artifacts


def compile_preparation(
    context: ProjectContext,
    requested: int | Literal["auto"],
    artifacts: list[PreparedArtifact],
    repairs: list[MigrationRepair],
    warnings: list[str],
    drafts: list[FilmDraft],
) -> PreparedCoreMigration:
    records = [_record(context, artifact) for artifact in artifacts]
    migration_id = _migration_id(records)
    records = [
        item.model_copy(
            update={
                "legacy_stamp_archive": (
                    f"artifacts/migrations/{migration_id}/original-stamps/{item.artifact}.meta.json"
                )
            }
        )
        for item in records
    ]
    film_count = len(drafts)
    return PreparedCoreMigration(
        migration_id=migration_id,
        requested_films=requested,
        film_count=film_count,
        artifacts=artifacts,
        records=records,
        repairs=repairs,
        warnings=warnings,
        directory_moves=_directory_moves(context, migration_id, film_count),
        drafts=drafts,
    )


def _unchanged(data: tuple[Path, str, str], model: object, current: str) -> PreparedArtifact:
    path, text, legacy = data
    return PreparedArtifact(
        path,
        type(model).__name__,
        text,
        text,
        _exact_text(stamp_path(path)),
        legacy,
        current,
        {},
    )


def _changed(
    data: tuple[Path, str, str, str],
    model: object,
    current: str,
    dependencies: dict[str, str] | None = None,
) -> PreparedArtifact:
    path, original, migrated, legacy = data
    return PreparedArtifact(
        path,
        type(model).__name__,
        original,
        migrated,
        _exact_text(stamp_path(path)),
        legacy,
        current,
        dependencies or {},
    )


def _record(context: ProjectContext, artifact: PreparedArtifact) -> MigrationArtifactRecord:
    before = artifact_fingerprint(artifact.path)
    after = hashlib.sha256(artifact.migrated_text.encode("utf-8")).hexdigest()
    return MigrationArtifactRecord(
        artifact=relative_path(context, artifact.path),
        model=artifact.model_name,
        legacy_input_fingerprint=artifact.legacy_input,
        current_input_fingerprint=artifact.current_input,
        before_fingerprint=before,
        after_fingerprint=after,
        changed=before != after,
        legacy_stamp_archive="",
    )


def _exact_text(path: Path) -> str:
    """保留旧元数据原始换行，确保归档逐字节一致。"""

    with path.open("r", encoding="utf-8", newline="") as stream:
        return stream.read()


def _migration_id(records: list[MigrationArtifactRecord]) -> str:
    seed = "|".join(
        f"{item.artifact}:{item.before_fingerprint}:{item.legacy_input_fingerprint}"
        for item in records
    )
    return f"core-{hashlib.sha256(seed.encode('utf-8')).hexdigest()[:16]}"


def _directory_moves(
    context: ProjectContext, migration_id: str, film_count: int
) -> list[MigrationDirectoryMove]:
    moves: list[MigrationDirectoryMove] = []
    for number in range(1, film_count + 1):
        root = context.paths.artifact("drafts", f"film-{number:02d}")
        scenes = root / "scenes"
        if not scenes.is_dir():
            raise Novel2ScriptError(f"缺少第 {number} 部旧 scenes 目录，无法建立空版本链基线。")
        for name in ("scenes", "revisions"):
            source = root / name
            destination = root / f"legacy-{migration_id}-{name}"
            moves.append(
                MigrationDirectoryMove(
                    source=relative_path(context, source),
                    destination=relative_path(context, destination),
                    exists=source.is_dir(),
                )
            )
    return moves
