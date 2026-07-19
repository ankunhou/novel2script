"""按 7f3caa0 协议复算旧核心缓存指纹。"""

import hashlib
import json
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ValidationError

from novel2script.domain.cache_migration import LegacyArtifactStamp
from novel2script.domain.story import StoryBible
from novel2script.errors import Novel2ScriptError
from novel2script.infrastructure.cache import stamp_path
from novel2script.infrastructure.json_store import read_model
from novel2script.infrastructure.project import ProjectContext

LEGACY_PROMPT_VERSION = "2.0.0"
LEGACY_DRAFT_PROMPT_VERSION = "draft-v4-budget-density"


def legacy_fingerprint(*parts: object) -> str:
    """完整复现 7f3caa0 的稳定指纹公式。"""

    payload = json.dumps(
        [LEGACY_PROMPT_VERSION, *(_normalize(part) for part in parts)],
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        default=str,
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def read_json_object(path: Path) -> dict[str, object]:
    """读取原始 JSON 对象，避免迁移前由新模型静默补默认字段。"""

    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as error:
        raise Novel2ScriptError(f"无法读取旧产物：{path}") from error
    if not isinstance(value, dict):
        raise Novel2ScriptError(f"旧产物不是 JSON 对象：{path}")
    return value


def validate_legacy_stamp(
    context: ProjectContext,
    artifact: Path,
    expected_input: str,
) -> LegacyArtifactStamp:
    """验证旧戳版本、模型和逐级复算的输入指纹。"""

    stamp = read_legacy_stamp(context, artifact)
    if stamp.input_fingerprint != expected_input:
        raise Novel2ScriptError(f"{artifact.name} 的旧输入指纹不匹配，拒绝迁移。")
    return stamp


def read_legacy_stamp(
    context: ProjectContext,
    artifact: Path,
) -> LegacyArtifactStamp:
    """先验证旧戳的固定协议头，供请求参数反推使用。"""

    try:
        stamp = read_model(stamp_path(artifact), LegacyArtifactStamp)
    except (OSError, ValueError, ValidationError) as error:
        raise Novel2ScriptError(f"{artifact.name} 缺少有效的 7f3caa0 旧缓存戳。") from error
    if stamp.prompt_version != LEGACY_PROMPT_VERSION:
        raise Novel2ScriptError(
            f"{artifact.name} 的旧 Prompt 版本为 {stamp.prompt_version}，"
            f"预期 {LEGACY_PROMPT_VERSION}。"
        )
    if stamp.model_id != context.config.model.model_id:
        raise Novel2ScriptError(
            f"{artifact.name} 的旧模型为 {stamp.model_id}，"
            f"当前项目配置为 {context.config.model.model_id}。"
        )
    return stamp


def infer_requested_films(
    context: ProjectContext,
    bible: StoryBible,
    target_runtime: int,
    stamped_input: str,
) -> int | Literal["auto"]:
    """用旧戳反推出未写入原始 candidates JSON 的请求参数。"""

    configured = context.config.adaptation.films
    possible: list[int | Literal["auto"]] = [configured, "auto"]
    possible.extend(range(1, context.config.adaptation.max_films + 1))
    matched: list[int | Literal["auto"]] = []
    for candidate in possible:
        if candidate in matched:
            continue
        expected = legacy_fingerprint(
            bible,
            candidate,
            target_runtime,
            context.config.model,
        )
        if expected == stamped_input:
            matched.append(candidate)
    if len(matched) != 1:
        raise Novel2ScriptError("无法由 candidates 旧戳唯一还原 requested_films，拒绝猜测迁移。")
    return matched[0]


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
