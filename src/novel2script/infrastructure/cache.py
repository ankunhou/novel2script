"""稳定内容指纹和缓存元数据。"""

import hashlib
import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ValidationError

from novel2script.domain.cache import ArtifactStamp
from novel2script.infrastructure.json_store import read_model, write_model
from novel2script.prompts import PROMPT_VERSION

type OutputModel = type[BaseModel]
STRUCTURED_FINGERPRINT_VERSION = "structured-output-v1"


def fingerprint(*parts: object) -> str:
    """对 Pydantic 模型和普通 JSON 数据生成稳定 SHA-256。"""

    normalized = [PROMPT_VERSION, *(_normalize(part) for part in parts)]
    payload = json.dumps(
        normalized,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        default=str,
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def schema_fingerprint(*output_types: OutputModel) -> str:
    """为结构化输出类型生成稳定哈希，Schema 演进会自然使旧缓存过期。"""

    schemas = [
        {
            "type": f"{output_type.__module__}.{output_type.__qualname__}",
            "schema": output_type.model_json_schema(),
        }
        for output_type in output_types
    ]
    payload = json.dumps(
        schemas,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def generation_fingerprint(
    output_types: OutputModel | tuple[OutputModel, ...],
    *prompt_inputs: object,
) -> str:
    """统一绑定 Prompt 输入、全局版本和结构化输出 Schema。"""

    normalized_types = output_types if isinstance(output_types, tuple) else (output_types,)
    return fingerprint(
        STRUCTURED_FINGERPRINT_VERSION,
        schema_fingerprint(*normalized_types),
        *prompt_inputs,
    )


def _normalize(value: object) -> object:
    if isinstance(value, BaseModel):
        return value.model_dump(mode="json", exclude_none=True)
    if isinstance(value, Path):
        return str(value)
    if isinstance(value, dict):
        return {str(key): _normalize(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_normalize(item) for item in value]
    return value


def stamp_path(artifact: Path) -> Path:
    """返回与产物并列的元数据路径。"""

    return artifact.with_suffix(f"{artifact.suffix}.meta.json")


def artifact_fingerprint(artifact: Path) -> str:
    """按落盘字节计算产物内容哈希，直接改写或重排 JSON 都会被识别。"""

    digest = hashlib.sha256()
    with artifact.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _read_current_stamp(artifact: Path) -> ArtifactStamp | None:
    metadata = stamp_path(artifact)
    if not artifact.is_file() or not metadata.is_file():
        return None
    try:
        stamp = read_model(metadata, ArtifactStamp)
        current_artifact_fingerprint = artifact_fingerprint(artifact)
    except (OSError, ValueError, ValidationError):
        return None
    if (
        stamp.prompt_version != PROMPT_VERSION
        or stamp.artifact_fingerprint != current_artifact_fingerprint
        or not _migration_audit_is_current(artifact, stamp)
    ):
        return None
    return stamp


def _migration_audit_is_current(artifact: Path, stamp: ArtifactStamp) -> bool:
    """迁移产物必须持续绑定项目内同一份审计文件。"""

    if stamp.provenance == "generated":
        return True
    root = next(
        (
            parent
            for parent in (artifact.parent, *artifact.parents)
            if (parent / "novel2script.toml").is_file()
        ),
        None,
    )
    if root is None:
        return False
    relative = Path(stamp.migration_audit_path)
    if relative.is_absolute():
        return False
    audit = (root / relative).resolve()
    try:
        audit.relative_to(root.resolve())
    except ValueError:
        return False
    try:
        return audit.is_file() and artifact_fingerprint(audit) == stamp.migration_audit_fingerprint
    except OSError:
        return False


def cache_is_current(artifact: Path, expected_fingerprint: str) -> bool:
    """产物和元数据都存在且依赖指纹相同才视为命中。"""

    stamp = _read_current_stamp(artifact)
    return stamp is not None and stamp.input_fingerprint == expected_fingerprint


def cache_dependencies_are_current(
    artifact: Path,
    expected_dependencies: dict[str, str],
) -> bool:
    """在无法重建全部运行参数时，校验具名上游依赖和产物内容。"""

    stamp = _read_current_stamp(artifact)
    if stamp is None:
        return False
    return all(stamp.dependencies.get(key) == value for key, value in expected_dependencies.items())


def write_stamp(
    artifact: Path,
    input_fingerprint: str,
    model_id: str,
    *,
    dependencies: dict[str, str] | None = None,
    provenance: Literal["generated", "migrated"] = "generated",
    migration_audit_path: str = "",
    migration_audit_fingerprint: str = "",
) -> None:
    """在产物成功落盘后写入缓存指纹。"""

    write_model(
        stamp_path(artifact),
        ArtifactStamp(
            input_fingerprint=input_fingerprint,
            artifact_fingerprint=artifact_fingerprint(artifact),
            prompt_version=PROMPT_VERSION,
            model_id=model_id,
            created_at=datetime.now(UTC),
            dependencies=dependencies or {},
            provenance=provenance,
            migration_audit_path=migration_audit_path,
            migration_audit_fingerprint=migration_audit_fingerprint,
        ),
    )


def refresh_stamp(artifact: Path) -> None:
    """受信任的版本化写回后，仅刷新产物内容哈希并保留原输入依赖。"""

    metadata = stamp_path(artifact)
    if not artifact.is_file() or not metadata.is_file():
        raise FileNotFoundError(f"无法刷新缓存戳，产物或元数据不存在：{artifact}")
    stamp = read_model(metadata, ArtifactStamp)
    write_model(
        metadata,
        stamp.model_copy(update={"artifact_fingerprint": artifact_fingerprint(artifact)}),
    )
