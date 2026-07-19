"""项目配置、运行时密钥和标准目录。"""

import json
import tomllib
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from novel2script.domain.metrics import RuntimeEstimationProfile
from novel2script.errors import ProjectNotInitializedError

CONFIG_FILE = "novel2script.toml"


class ProjectSection(BaseModel):
    """项目元信息。"""

    name: str = Field(min_length=1)
    language: str = "zh-CN"


class ModelSection(BaseModel):
    """模型调用配置，密钥刻意不在此处定义。"""

    model_id: str = "deepseek-v4-pro"
    base_url: str = "https://api.deepseek.com"
    temperature: float = Field(default=0.2, ge=0, le=2)
    creative_temperature: float = Field(default=0.7, ge=0, le=2)
    max_retries: int = Field(default=3, ge=1, le=8)
    retry_base_seconds: float = Field(default=1.5, ge=0.1, le=30)
    request_timeout_seconds: float = Field(default=300, ge=30, le=1_800)


class AdaptationSection(BaseModel):
    """默认电影改编目标。"""

    films: int | Literal["auto"] = "auto"
    max_films: int = Field(default=3, ge=1, le=9)
    runtime_minutes: int = Field(default=110, ge=60, le=240)
    structure: Literal["three_act", "five_act", "custom"] = "three_act"


class QualitySection(BaseModel):
    """篇幅收敛和锁稿验收阈值。"""

    min_runtime_ratio: float = Field(default=0.85, ge=0.5, le=1)
    max_runtime_ratio: float = Field(default=1.15, ge=1, le=1.8)
    replan_runtime_ratio: float = Field(default=0.7, ge=0.3, le=0.9)
    min_round_progress_minutes: float = Field(default=2, ge=0, le=30)

    @model_validator(mode="after")
    def validate_runtime_ratios(self) -> "QualitySection":
        if self.replan_runtime_ratio >= self.min_runtime_ratio:
            raise ValueError("replan_runtime_ratio 必须小于 min_runtime_ratio。")
        return self


class ProcessingSection(BaseModel):
    """长文本切分、归并和并发限制。"""

    chunk_chars: int = Field(default=16_000, ge=2_000, le=80_000)
    chunk_overlap_chars: int = Field(default=500, ge=0, le=5_000)
    reduce_batch_chars: int = Field(default=80_000, ge=10_000, le=200_000)
    concurrency: int = Field(default=6, ge=1, le=32)
    min_concurrency: int = Field(default=2, ge=1, le=32)
    concurrency_recovery_successes: int = Field(default=12, ge=1, le=100)
    chapter_pattern: str = (
        r"(?m)^[ \t]*(?:第[零〇一二三四五六七八九十百千万两\d]+[章回卷部集节]|"
        r"序章|楔子|引子|尾声|后记|番外)[^\n]{0,80}$"
    )

    @model_validator(mode="after")
    def validate_concurrency_range(self) -> "ProcessingSection":
        """确保限流后的最低并发不高于正常并发。"""

        if self.min_concurrency > self.concurrency:
            raise ValueError("min_concurrency 不能大于 concurrency。")
        return self


class ProjectConfig(BaseModel):
    """从项目 TOML 文件加载的完整配置。"""

    project: ProjectSection
    model: ModelSection = Field(default_factory=ModelSection)
    adaptation: AdaptationSection = Field(default_factory=AdaptationSection)
    quality: QualitySection = Field(default_factory=QualitySection)
    processing: ProcessingSection = Field(default_factory=ProcessingSection)
    estimation: RuntimeEstimationProfile = Field(default_factory=RuntimeEstimationProfile)


class RuntimeSettings(BaseSettings):
    """只从进程环境读取的敏感运行配置。"""

    model_config = SettingsConfigDict(extra="ignore")

    deepseek_api_key: SecretStr | None = Field(
        default=None,
        validation_alias="DEEPSEEK_API_KEY",
    )


def load_runtime_settings(root: Path | None = None) -> RuntimeSettings:
    """读取进程环境，并从项目目录向上寻找最近的 .env。"""

    env_file = _find_env_file(root) if root is not None else None
    return RuntimeSettings(
        _env_file=env_file,
        _env_file_encoding="utf-8",
    )


def _find_env_file(start: Path) -> Path | None:
    current = start.expanduser().resolve()
    for candidate in (current, *current.parents):
        path = candidate / ".env"
        if path.is_file():
            return path
    return None


@dataclass(frozen=True, slots=True)
class ProjectPaths:
    """项目内所有标准路径，避免业务代码散落字符串。"""

    root: Path

    @property
    def config(self) -> Path:
        return self.root / CONFIG_FILE

    @property
    def runtime(self) -> Path:
        return self.root / ".novel2script"

    @property
    def state(self) -> Path:
        return self.runtime / "state.json"

    @property
    def artifacts(self) -> Path:
        return self.root / "artifacts"

    @property
    def output(self) -> Path:
        return self.root / "output"

    def artifact(self, *parts: str) -> Path:
        return self.artifacts.joinpath(*parts)


def find_project_root(start: Path | None = None) -> Path:
    """从当前目录向上寻找项目配置。"""

    current = (start or Path.cwd()).resolve()
    for candidate in (current, *current.parents):
        if (candidate / CONFIG_FILE).is_file():
            return candidate
    raise ProjectNotInitializedError(f"未找到 {CONFIG_FILE}，请先运行 n2s init。")


def load_project_config(root: Path) -> ProjectConfig:
    """读取并校验项目 TOML。"""

    config_path = root / CONFIG_FILE
    if not config_path.is_file():
        raise ProjectNotInitializedError(f"项目缺少配置文件：{config_path}")
    with config_path.open("rb") as stream:
        return ProjectConfig.model_validate(tomllib.load(stream))


def render_default_config(name: str) -> str:
    """生成便于中文用户直接编辑的默认配置。"""

    quoted_name = json.dumps(name, ensure_ascii=False)
    return f"""[project]
name = {quoted_name}
language = "zh-CN"

[model]
model_id = "deepseek-v4-pro"
base_url = "https://api.deepseek.com"
temperature = 0.2
creative_temperature = 0.7
max_retries = 3
retry_base_seconds = 1.5
request_timeout_seconds = 300

[adaptation]
films = "auto"
max_films = 3
runtime_minutes = 110
structure = "three_act"

[quality]
min_runtime_ratio = 0.85
max_runtime_ratio = 1.15
replan_runtime_ratio = 0.70
min_round_progress_minutes = 2.0

[estimation]
calculation_version = "zh-screen-time-v2-configurable"
dialogue_chars_per_second = 4.2
narration_chars_per_second = 4.0
action_chars_per_second = 5.5
montage_chars_per_second = 4.5
dialogue_pause_seconds = 0.8
narration_pause_seconds = 0.8
action_beat_seconds = 1.8
montage_beat_seconds = 1.5
minimum_visual_seconds = 2.0
transition_seconds = 1.0
lines_per_page = 55

[processing]
chunk_chars = 16000
chunk_overlap_chars = 500
reduce_batch_chars = 80000
concurrency = 6
min_concurrency = 2
concurrency_recovery_successes = 12
"""
