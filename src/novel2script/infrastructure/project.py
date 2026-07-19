"""项目初始化、上下文加载和阶段状态维护。"""

from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from novel2script.config import (
    ProjectConfig,
    ProjectPaths,
    find_project_root,
    load_project_config,
    render_default_config,
)
from novel2script.domain.state import ProjectState, StageName, StageRecord
from novel2script.errors import Novel2ScriptError
from novel2script.infrastructure.json_store import read_model, write_model


@dataclass(frozen=True, slots=True)
class ProjectContext:
    """一次命令执行期间共享的不可变项目上下文。"""

    paths: ProjectPaths
    config: ProjectConfig


def initialize_project(root: Path, name: str, force: bool = False) -> ProjectContext:
    """创建配置和标准目录，不触碰目录中的原著。"""

    resolved = root.resolve()
    paths = ProjectPaths(resolved)
    if paths.config.exists() and not force:
        raise Novel2ScriptError(f"项目已经初始化：{paths.config}")

    resolved.mkdir(parents=True, exist_ok=True)
    paths.runtime.mkdir(parents=True, exist_ok=True)
    paths.artifacts.mkdir(parents=True, exist_ok=True)
    paths.output.mkdir(parents=True, exist_ok=True)
    paths.config.write_text(
        render_default_config(name),
        encoding="utf-8",
        newline="\n",
    )

    now = datetime.now(UTC)
    state = ProjectState(project_name=name, created_at=now, updated_at=now)
    state.stages["initialized"] = StageRecord(
        stage="initialized",
        completed_at=now,
        artifact=paths.config.name,
        detail="项目目录初始化完成",
    )
    write_model(paths.state, state)
    return ProjectContext(paths=paths, config=load_project_config(resolved))


def load_context(start: Path | None = None) -> ProjectContext:
    """寻找并加载当前项目。"""

    root = find_project_root(start)
    return ProjectContext(
        paths=ProjectPaths(root),
        config=load_project_config(root),
    )


def load_state(context: ProjectContext) -> ProjectState:
    """加载项目状态；初始化后的项目必须始终存在状态文件。"""

    return read_model(context.paths.state, ProjectState)


def mark_stage(
    context: ProjectContext,
    stage: StageName,
    artifact: Path | None = None,
    detail: str = "",
) -> ProjectState:
    """原子更新阶段状态。"""

    from novel2script.infrastructure.locking import project_write_lock

    with project_write_lock(context):
        state = load_state(context)
        now = datetime.now(UTC)
        relative_artifact = ""
        if artifact is not None:
            try:
                relative_artifact = str(artifact.relative_to(context.paths.root))
            except ValueError:
                relative_artifact = str(artifact)
        state.stages[stage] = StageRecord(
            stage=stage,
            completed_at=now,
            artifact=relative_artifact,
            detail=detail,
        )
        state.updated_at = now
        write_model(context.paths.state, state)
        return state
