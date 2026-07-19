"""领域模型的公共基础配置。"""

from pydantic import BaseModel, ConfigDict


class DomainModel(BaseModel):
    """严格领域模型，拒绝模型输出中的未知字段。"""

    model_config = ConfigDict(
        extra="forbid",
        str_strip_whitespace=True,
        validate_assignment=True,
    )
