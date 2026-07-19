"""UTF-8、原子写入的 Pydantic JSON 存储。"""

import json
import os
from pathlib import Path
from tempfile import mkstemp

from pydantic import BaseModel

from novel2script.errors import ArtifactNotFoundError


def write_model(path: Path, model: BaseModel) -> None:
    """先写临时文件再替换，防止中断留下半个 JSON。"""

    content = model.model_dump_json(indent=2, exclude_none=True)
    atomic_write_text(path, f"{content}\n")


def read_model[ModelT: BaseModel](path: Path, model_type: type[ModelT]) -> ModelT:
    """读取并按指定 Pydantic 模型校验。"""

    if not path.is_file():
        raise ArtifactNotFoundError(f"缺少上游产物：{path}")
    return model_type.model_validate_json(path.read_text(encoding="utf-8"))


def write_json(path: Path, value: object) -> None:
    """写入不需要 Pydantic 包装的少量诊断信息。"""

    atomic_write_text(path, json.dumps(value, ensure_ascii=False, indent=2) + "\n")


def atomic_write_text(
    path: Path,
    content: str,
    *,
    encoding: str = "utf-8",
    newline: str | None = None,
) -> None:
    """使用同目录唯一临时文件写文本，并原子替换目标。"""

    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, raw_path = mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
    temporary = Path(raw_path)
    try:
        with os.fdopen(descriptor, "w", encoding=encoding, newline=newline) as stream:
            stream.write(content)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def unique_temporary_path(path: Path) -> Path:
    """为必须自行写文件的渲染器分配同目录唯一临时路径。"""

    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, raw_path = mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
    os.close(descriptor)
    return Path(raw_path)
