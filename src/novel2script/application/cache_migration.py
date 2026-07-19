"""core-only 旧缓存与汇总草稿显式迁移。"""

import hashlib
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal

from novel2script.application.cache_migration_plan import PreparedCoreMigration
from novel2script.application.cache_migration_prepare import (
    EXCLUDED_CATEGORIES,
    prepare_core_migration,
)
from novel2script.application.cache_migration_transaction import (
    AtomicMigrationTransaction,
    DirectorySwap,
)
from novel2script.application.cache_migration_validation import relative_path
from novel2script.domain.base import DomainModel
from novel2script.domain.cache import ArtifactStamp
from novel2script.domain.cache_migration import (
    CoreCacheMigrationAudit,
    CoreCacheMigrationPreview,
)
from novel2script.errors import Novel2ScriptError
from novel2script.infrastructure.cache import cache_is_current, stamp_path
from novel2script.infrastructure.locking import project_write_lock
from novel2script.infrastructure.project import ProjectContext
from novel2script.prompts import PROMPT_VERSION


class CoreCacheMigrationService:
    """默认只读预演；显式理由通过后才执行完整迁移事务。"""

    def __init__(self, context: ProjectContext) -> None:
        self.context = context

    def preview(self) -> CoreCacheMigrationPreview:
        prepared = prepare_core_migration(self.context)
        return self._result(prepared, "preview")

    def apply(self, reason: str) -> CoreCacheMigrationPreview:
        normalized_reason = reason.strip()
        if not normalized_reason:
            raise Novel2ScriptError("应用旧缓存迁移必须通过 --reason 提供非空理由。")
        with project_write_lock(self.context):
            prepared = prepare_core_migration(self.context)
            audit_path = self._audit_path(prepared.migration_id)
            migration_root = audit_path.parent
            if migration_root.exists():
                raise Novel2ScriptError(f"迁移审计目录已存在，拒绝覆盖：{migration_root}")
            now = datetime.now(UTC)
            audit = CoreCacheMigrationAudit(
                migration_id=prepared.migration_id,
                created_at=now,
                applied_at=now,
                reason=normalized_reason,
                prompt_version=PROMPT_VERSION,
                model_id=self.context.config.model.model_id,
                requested_films=prepared.requested_films,
                film_count=prepared.film_count,
                artifacts=prepared.records,
                repairs=prepared.repairs,
                warnings=prepared.warnings,
                directory_moves=prepared.directory_moves,
                excluded_categories=EXCLUDED_CATEGORIES,
            )
            audit_text = _model_text(audit, exclude_none=False)
            audit_hash = hashlib.sha256(audit_text.encode("utf-8")).hexdigest()
            files = self._file_payloads(prepared, audit_path, audit_text, audit_hash, now)
            directories = self._directory_swaps(prepared)
            transaction = AtomicMigrationTransaction(
                self.context.paths.root,
                prepared.migration_id,
            )
            transaction.apply(
                files,
                directories,
                verify=lambda: self._verify(prepared),
            )
            return self._result(prepared, "applied")

    def _file_payloads(
        self,
        prepared: PreparedCoreMigration,
        audit_path: Path,
        audit_text: str,
        audit_hash: str,
        created_at: datetime,
    ) -> dict[Path, str]:
        files: dict[Path, str] = {}
        audit_relative = relative_path(self.context, audit_path)
        records = {record.artifact: record for record in prepared.records}
        for artifact in prepared.artifacts:
            relative = relative_path(self.context, artifact.path)
            record = records[relative]
            files[artifact.path] = artifact.migrated_text
            stamp = ArtifactStamp(
                input_fingerprint=artifact.current_input,
                artifact_fingerprint=record.after_fingerprint,
                prompt_version=PROMPT_VERSION,
                model_id=self.context.config.model.model_id,
                created_at=created_at,
                dependencies=artifact.dependencies,
                provenance="migrated",
                migration_audit_path=audit_relative,
                migration_audit_fingerprint=audit_hash,
            )
            files[stamp_path(artifact.path)] = _model_text(stamp)
            files[self.context.paths.root / record.legacy_stamp_archive] = (
                artifact.legacy_stamp_text
            )
        for number, artifact in enumerate(prepared.artifacts[-prepared.film_count :], start=1):
            archive = audit_path.parent / "original" / "drafts" / f"film-{number:02d}.json"
            files[archive] = artifact.original_text
        files[audit_path] = audit_text
        return files

    def _directory_swaps(
        self,
        prepared: PreparedCoreMigration,
    ) -> list[DirectorySwap]:
        swaps: list[DirectorySwap] = []
        drafts_by_film = {draft.film_number: draft for draft in prepared.drafts}
        for move in prepared.directory_moves:
            source = self.context.paths.root / move.source
            archive = self.context.paths.root / move.destination
            replacement: dict[str, str] | None = None
            if source.name == "scenes":
                film_number = int(source.parent.name.removeprefix("film-"))
                replacement = {
                    f"{scene.scene_id}.json": _model_text(scene)
                    for scene in drafts_by_film[film_number].scenes
                }
            swaps.append(DirectorySwap(source, archive, replacement))
        return swaps

    def _verify(self, prepared: PreparedCoreMigration) -> None:
        failed = [
            relative_path(self.context, artifact.path)
            for artifact in prepared.artifacts
            if not cache_is_current(artifact.path, artifact.current_input)
        ]
        if failed:
            raise Novel2ScriptError(f"迁移后缓存复核失败：{failed}")
        for number, draft in enumerate(prepared.drafts, start=1):
            scene_root = self.context.paths.artifact("drafts", f"film-{number:02d}", "scenes")
            expected = {f"{scene.scene_id}.json" for scene in draft.scenes}
            actual = {path.name for path in scene_root.glob("*.json")}
            if actual != expected or list(scene_root.glob("*.meta.json")):
                raise Novel2ScriptError(f"第 {number} 部空版本链基线物化不完整。")

    def _result(
        self,
        prepared: PreparedCoreMigration,
        mode: Literal["preview", "applied"],
    ) -> CoreCacheMigrationPreview:
        return CoreCacheMigrationPreview(
            migration_id=prepared.migration_id,
            mode=mode,
            audit_path=relative_path(self.context, self._audit_path(prepared.migration_id)),
            requested_films=prepared.requested_films,
            film_count=prepared.film_count,
            artifacts=prepared.records,
            repairs=prepared.repairs,
            warnings=prepared.warnings,
            directory_moves=prepared.directory_moves,
            excluded_categories=EXCLUDED_CATEGORIES,
        )

    def _audit_path(self, migration_id: str) -> Path:
        return self.context.paths.artifact("migrations", migration_id, "audit.json")


def _model_text(model: DomainModel, *, exclude_none: bool = True) -> str:
    return model.model_dump_json(indent=2, exclude_none=exclude_none) + "\n"
