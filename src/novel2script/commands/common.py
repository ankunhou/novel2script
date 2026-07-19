"""CLI 共享输出、异常处理和模型工厂。"""

from collections.abc import Callable
from functools import wraps
from pathlib import Path

import typer
from pydantic import ValidationError
from rich.console import Console

from novel2script.config import load_runtime_settings
from novel2script.errors import Novel2ScriptError
from novel2script.infrastructure.project import ProjectContext
from novel2script.infrastructure.project import load_context as _load_context
from novel2script.llm import AgnoStructuredGenerator

console = Console()
_project_start: Path | None = None


def set_project_path(path: Path | None) -> None:
    """保存全局 --project，供所有子命令统一加载项目。"""

    global _project_start
    _project_start = path


def load_cli_context() -> ProjectContext:
    """从显式项目路径或当前目录加载上下文。"""

    return _load_context(_project_start)


def cli_guard[**Params, ReturnT](
    function: Callable[Params, ReturnT],
) -> Callable[Params, ReturnT]:
    """为会产生写入的命令添加项目锁和中文错误边界。"""

    return _guard(function, lock_project=True)


def read_guard[**Params, ReturnT](
    function: Callable[Params, ReturnT],
) -> Callable[Params, ReturnT]:
    """为纯查询命令添加错误边界，不等待长时间项目写锁。"""

    return _guard(function, lock_project=False)


def _guard[**Params, ReturnT](
    function: Callable[Params, ReturnT],
    *,
    lock_project: bool,
) -> Callable[Params, ReturnT]:
    """统一命令异常与可选项目级串行化。"""

    @wraps(function)
    def wrapped(*args: Params.args, **kwargs: Params.kwargs) -> ReturnT:
        try:
            if not lock_project or function.__name__ in {
                "init_command",
                "split_volume_command",
            }:
                return function(*args, **kwargs)
            context = load_cli_context()
            from novel2script.infrastructure.locking import project_write_lock

            with project_write_lock(context):
                return function(*args, **kwargs)
        except (Novel2ScriptError, ValidationError, typer.BadParameter) as error:
            console.print(f"[bold red]错误：[/bold red]{error}")
            raise typer.Exit(code=1) from error

    return wrapped


def progress(message: str) -> None:
    """统一的中文阶段进度输出。"""

    console.print(f"[cyan]→[/cyan] {message}")


def build_generator(context: ProjectContext) -> AgnoStructuredGenerator:
    """只在需要模型的命令中读取密钥并构造生成器。"""

    return AgnoStructuredGenerator(
        context.config.model,
        context.config.processing,
        load_runtime_settings(context.paths.root),
        context.paths.artifact("metrics", "llm-calls.jsonl"),
    )
