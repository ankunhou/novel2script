"""core-only 旧缓存显式迁移测试。"""

import json

import pytest
from typer.testing import CliRunner

from novel2script.application.cache_migration import CoreCacheMigrationService
from novel2script.cli import app
from novel2script.domain.cache import ArtifactStamp
from novel2script.domain.cache_migration import (
    CoreCacheMigrationAudit,
    LegacyArtifactStamp,
)
from novel2script.errors import Novel2ScriptError
from novel2script.infrastructure.cache import cache_is_current, stamp_path
from novel2script.infrastructure.json_store import read_model, write_model
from tests.cache_migration_fixture import legacy_single, legacy_trilogy
from tests.cache_migration_fixture_io import snapshot_project


def test_preview_is_default_and_writes_nothing(tmp_path) -> None:
    context = legacy_trilogy(tmp_path)
    before = snapshot_project(context)

    result = CoreCacheMigrationService(context).preview()

    assert result.mode == "preview"
    assert result.requested_films == 3
    assert len(result.artifacts) == 11
    assert len(result.repairs) == 1
    assert snapshot_project(context) == before
    assert not context.paths.artifact("migrations").exists()


def test_cli_cache_migrate_defaults_to_read_only_preview(tmp_path) -> None:
    context = legacy_trilogy(tmp_path)
    before = snapshot_project(context)

    result = CliRunner().invoke(
        app,
        ["--project", str(context.paths.root), "cache-migrate"],
    )

    assert result.exit_code == 0
    assert "当前为预演，未写入任何文件" in result.stdout
    assert snapshot_project(context) == before


def test_single_film_preview_derives_core_artifact_count(tmp_path) -> None:
    context = legacy_single(tmp_path)

    result = CoreCacheMigrationService(context).preview()

    assert result.film_count == 1
    assert len(result.artifacts) == 6
    assert all(not item.artifact.endswith("series_continuity.json") for item in result.artifacts)


def test_cli_apply_uses_service_level_project_lock(tmp_path) -> None:
    context = legacy_trilogy(tmp_path)

    result = CliRunner().invoke(
        app,
        [
            "--project",
            str(context.paths.root),
            "cache-migrate",
            "--apply",
            "--reason",
            "CLI 锁测试",
        ],
    )

    assert result.exit_code == 0
    assert "迁移完成" in result.stdout
    assert (context.paths.runtime / "write.lock").is_file()


def test_apply_rejects_blank_reason_without_writes(tmp_path) -> None:
    context = legacy_trilogy(tmp_path)
    before = snapshot_project(context)

    with pytest.raises(Novel2ScriptError, match="--reason"):
        CoreCacheMigrationService(context).apply("  ")

    assert snapshot_project(context) == before


def test_preview_rejects_wrong_legacy_fingerprint(tmp_path) -> None:
    context = legacy_trilogy(tmp_path)
    plan_path = context.paths.artifact("plans", "candidates.json")
    metadata = stamp_path(plan_path)
    stamp = read_model(metadata, LegacyArtifactStamp)
    write_model(metadata, stamp.model_copy(update={"input_fingerprint": "f" * 64}))

    with pytest.raises(Novel2ScriptError, match="无法由 candidates 旧戳"):
        CoreCacheMigrationService(context).preview()


def test_apply_repairs_evidence_archives_chains_and_excludes_reviews(tmp_path) -> None:
    context = legacy_trilogy(tmp_path)
    review = context.paths.artifact("reviews", "film-01.json")
    review_meta = context.paths.artifact("reviews", "film-01.json.meta.json")
    review_before = (review.read_bytes(), review_meta.read_bytes())
    story_meta = stamp_path(context.paths.artifact("analysis", "story_bible.json"))
    story_meta_before = story_meta.read_bytes()

    result = CoreCacheMigrationService(context).apply("升级到可验证缓存协议")

    assert result.mode == "applied"
    draft_path = context.paths.artifact("drafts", "film-01.json")
    migrated = json.loads(draft_path.read_text(encoding="utf-8"))
    evidence = migrated["scenes"][0]["continuity"]["changes"][0]["evidence_block"]
    assert evidence is None

    audit_path = context.paths.root / result.audit_path
    audit = read_model(audit_path, CoreCacheMigrationAudit)
    assert audit.reason == "升级到可验证缓存协议"
    assert audit.repairs[0].before == 99
    assert audit.repairs[0].after is None
    assert audit.excluded_categories == ["reviews", "quality", "per-scene-cache"]
    story_record = next(
        item for item in audit.artifacts if item.artifact.endswith("story_bible.json")
    )
    assert (context.paths.root / story_record.legacy_stamp_archive).read_bytes() == (
        story_meta_before
    )
    original = json.loads(
        (audit_path.parent / "original" / "drafts" / "film-01.json").read_text(encoding="utf-8")
    )
    assert original["scenes"][0]["continuity"]["changes"][0]["evidence_block"] == 99

    film_root = context.paths.artifact("drafts", "film-01")
    assert (film_root / f"legacy-{result.migration_id}-scenes").is_dir()
    assert (film_root / f"legacy-{result.migration_id}-revisions").is_dir()
    assert not (film_root / "revisions").exists()
    assert len(list((film_root / "scenes").glob("*.json"))) == 8
    assert not list((film_root / "scenes").glob("*.meta.json"))

    assert (review.read_bytes(), review_meta.read_bytes()) == review_before
    assert not cache_is_current(review, "0" * 64)
    assert all("reviews/" not in item.artifact for item in result.artifacts)


def test_tampered_migration_audit_invalidates_cache(tmp_path) -> None:
    context = legacy_trilogy(tmp_path)
    result = CoreCacheMigrationService(context).apply("验证审计绑定")
    artifact = context.paths.artifact("analysis", "story_bible.json")
    stamp = read_model(stamp_path(artifact), ArtifactStamp)
    assert stamp.provenance == "migrated"
    assert cache_is_current(artifact, stamp.input_fingerprint)

    audit_path = context.paths.root / result.audit_path
    audit_path.write_text(audit_path.read_text(encoding="utf-8") + " ", encoding="utf-8")

    assert not cache_is_current(artifact, stamp.input_fingerprint)
