"""一键运行、断点续跑、调用用量和按卷拆分命令。"""

import asyncio
from pathlib import Path
from typing import Annotated

import typer

from novel2script.application.runner import PipelineRunner
from novel2script.application.runtime_metrics import RuntimeMetricsService
from novel2script.application.split_volume import DEFAULT_VOLUME_PATTERN, VolumeSplitService
from novel2script.commands.common import (
    build_generator,
    cli_guard,
    console,
    load_cli_context,
    progress,
)
from novel2script.domain.runtime import PipelineRunResult
from novel2script.infrastructure.project import ProjectContext


def register(app: typer.Typer) -> None:
    app.command("run")(cli_guard(run_command))
    app.command("resume")(cli_guard(resume_command))
    app.command("split-volume")(cli_guard(split_volume_command))


def run_command(
    source: Annotated[Path | None, typer.Option("--source", help="尚未导入时使用的原著。")] = None,
    films: Annotated[str | None, typer.Option("--films", help="电影数或 auto。")] = None,
    runtime: Annotated[int | None, typer.Option("--runtime", min=60, max=240)] = None,
    auto_approve: Annotated[
        bool,
        typer.Option("--auto-approve", help="明确自动批准方案和初始大纲。"),
    ] = False,
    revision_rounds: Annotated[
        int,
        typer.Option("--revision-rounds", min=0, max=5, help="篇幅收敛最大修订轮数。"),
    ] = 1,
) -> None:
    """从原著执行到锁稿导出；默认在三个人工批准门暂停。"""

    selected_films = _parse_films(films)
    context = load_cli_context()
    result = asyncio.run(
        PipelineRunner(context, build_generator(context), progress).run(
            source=source,
            films=selected_films,
            runtime=runtime,
            auto_approve=auto_approve,
            revision_rounds=revision_rounds,
        )
    )
    _print_result(result)
    _print_estimate(context)


def resume_command(
    auto_approve: Annotated[
        bool | None,
        typer.Option("--auto-approve", help="覆盖检查点并自动通过方案和初始大纲批准门。"),
    ] = None,
    revision_rounds: Annotated[
        int | None,
        typer.Option("--revision-rounds", min=0, max=5, help="篇幅收敛最大修订轮数。"),
    ] = None,
) -> None:
    """从缓存产物和运行检查点继续，不重复已完成的模型调用。"""

    context = load_cli_context()
    result = asyncio.run(
        PipelineRunner(context, build_generator(context), progress).run(
            auto_approve=auto_approve,
            revision_rounds=revision_rounds,
        )
    )
    _print_result(result)
    _print_estimate(context)


def split_volume_command(
    source: Annotated[Path, typer.Argument(help="包含多卷的全集 TXT。")],
    volume: Annotated[int, typer.Option("--volume", min=1, help="要拆出的卷号。")],
    output: Annotated[Path | None, typer.Option("--output", help="输出 UTF-8 TXT。")] = None,
    pattern: Annotated[
        str, typer.Option("--pattern", help="卷标题正则。")
    ] = DEFAULT_VOLUME_PATTERN,
    force: Annotated[bool, typer.Option("--force", help="覆盖已有输出。")] = False,
) -> None:
    """按“第X卷”标题边界从全集拆出一卷，不调用模型。"""

    result = VolumeSplitService().run(source, volume, output, pattern, force)
    console.print(
        f"[bold green]拆卷完成：[/bold green]{result.title}，"
        f"{result.char_count:,} 字符 → {result.output_path}"
    )


def _print_result(result: PipelineRunResult) -> None:
    color = "green" if result.status == "completed" else "yellow"
    console.print(f"[bold {color}]{result.message}[/bold {color}]")
    if result.next_command:
        console.print(f"下一步：{result.next_command}")


def _print_estimate(context: ProjectContext) -> None:
    summary = RuntimeMetricsService(context).summarize()
    if summary.estimated_remaining_calls:
        console.print(
            f"当前估算剩余：{summary.estimated_remaining_calls} 次模型调用，"
            f"约 {_duration(summary.estimated_remaining_seconds)}。"
        )


def _parse_films(value: str | None) -> int | str | None:
    if value is None:
        return None
    normalized = value.strip().lower()
    if normalized == "auto":
        return normalized
    if normalized.isdigit() and int(normalized) > 0:
        return int(normalized)
    raise typer.BadParameter("--films 必须是正整数或 auto。")


def _duration(seconds: float) -> str:
    minutes = max(0, round(seconds / 60))
    hours, remainder = divmod(minutes, 60)
    return f"{hours} 小时 {remainder} 分钟" if hours else f"{remainder} 分钟"
