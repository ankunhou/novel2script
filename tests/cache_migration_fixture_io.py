"""旧缓存测试夹具的文件写入辅助。"""

from datetime import UTC, datetime
from pathlib import Path

from novel2script.domain.cache_migration import LegacyArtifactStamp
from novel2script.infrastructure.cache import stamp_path
from novel2script.infrastructure.json_store import write_json, write_model
from novel2script.infrastructure.project import ProjectContext


def snapshot_project(context: ProjectContext) -> dict[str, bytes]:
    return {
        path.relative_to(context.paths.root).as_posix(): path.read_bytes()
        for path in context.paths.root.rglob("*")
        if path.is_file()
    }


def write_excluded_artifacts(context: ProjectContext) -> None:
    write_json(context.paths.artifact("reviews", "film-01.json"), {"legacy_review": True})
    write_json(
        context.paths.artifact("reviews", "film-01.json.meta.json"),
        {"legacy_review_stamp": True},
    )
    write_json(
        context.paths.artifact("reviews", "film-01.dialogue.json"),
        {"legacy_quality": True},
    )


def write_legacy_stamp(
    context: ProjectContext,
    artifact: Path,
    input_fingerprint: str,
) -> None:
    write_model(
        stamp_path(artifact),
        LegacyArtifactStamp(
            input_fingerprint=input_fingerprint,
            prompt_version="2.0.0",
            model_id=context.config.model.model_id,
            created_at=datetime.now(UTC),
        ),
    )
