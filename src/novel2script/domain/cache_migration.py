"""核心缓存显式迁移的计划与审计模型。"""

from datetime import datetime
from typing import Literal

from pydantic import Field

from novel2script.domain.base import DomainModel


class LegacyArtifactStamp(DomainModel):
    """7f3caa0 使用的旧缓存戳。"""

    input_fingerprint: str = Field(min_length=64, max_length=64)
    prompt_version: str
    model_id: str
    created_at: datetime


class MigrationRepair(DomainModel):
    """一次保守且可逐项复核的数据修复。"""

    artifact: str
    json_path: str
    before: int | str | bool | None
    after: int | str | bool | None
    reason: str


class MigrationArtifactRecord(DomainModel):
    """单个核心产物的新旧谱系和内容哈希。"""

    artifact: str
    model: str
    legacy_input_fingerprint: str = Field(min_length=64, max_length=64)
    current_input_fingerprint: str = Field(min_length=64, max_length=64)
    before_fingerprint: str = Field(min_length=64, max_length=64)
    after_fingerprint: str = Field(min_length=64, max_length=64)
    changed: bool
    legacy_stamp_archive: str


class MigrationDirectoryMove(DomainModel):
    """旧逐场缓存或修订链的原子归档动作。"""

    source: str
    destination: str
    exists: bool


class CoreCacheMigrationAudit(DomainModel):
    """应用后由全部迁移缓存戳共同绑定的不可变审计。"""

    schema_version: Literal["core-cache-migration-v1"] = "core-cache-migration-v1"
    migration_id: str
    legacy_revision: Literal["7f3caa0"] = "7f3caa0"
    created_at: datetime
    applied_at: datetime
    reason: str = Field(min_length=1)
    prompt_version: str
    model_id: str
    requested_films: int | Literal["auto"]
    film_count: int = Field(ge=1, le=9)
    artifacts: list[MigrationArtifactRecord] = Field(min_length=6)
    repairs: list[MigrationRepair] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    directory_moves: list[MigrationDirectoryMove] = Field(default_factory=list)
    excluded_categories: list[str] = Field(default_factory=list)


class CoreCacheMigrationPreview(DomainModel):
    """默认预演结果；不写入项目。"""

    migration_id: str
    mode: Literal["preview", "applied"]
    audit_path: str
    requested_films: int | Literal["auto"]
    film_count: int = Field(ge=1, le=9)
    artifacts: list[MigrationArtifactRecord]
    repairs: list[MigrationRepair]
    warnings: list[str]
    directory_moves: list[MigrationDirectoryMove]
    excluded_categories: list[str]
