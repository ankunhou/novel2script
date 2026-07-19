"""模型产物缓存指纹。"""

from datetime import datetime
from typing import Literal

from pydantic import Field, model_validator

from novel2script.domain.base import DomainModel


class ArtifactStamp(DomainModel):
    """记录产物依赖，防止上游变化后误用旧缓存。"""

    input_fingerprint: str = Field(min_length=64, max_length=64)
    artifact_fingerprint: str = Field(min_length=64, max_length=64)
    prompt_version: str
    model_id: str
    created_at: datetime
    dependencies: dict[str, str] = Field(default_factory=dict)
    provenance: Literal["generated", "migrated"] = "generated"
    migration_audit_path: str = ""
    migration_audit_fingerprint: str = ""

    @model_validator(mode="after")
    def validate_migration_provenance(self) -> "ArtifactStamp":
        """迁移缓存必须绑定一份可复核且不可静默篡改的审计文件。"""

        has_audit = bool(self.migration_audit_path or self.migration_audit_fingerprint)
        if self.provenance == "migrated":
            if not self.migration_audit_path:
                raise ValueError("迁移缓存缺少 migration_audit_path")
            if len(self.migration_audit_fingerprint) != 64:
                raise ValueError("迁移缓存的审计哈希必须是 64 位 SHA-256")
        elif has_audit:
            raise ValueError("generated 缓存不得声明迁移审计信息")
        return self
