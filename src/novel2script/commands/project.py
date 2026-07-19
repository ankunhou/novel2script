"""项目初始化、导入、状态和诊断命令。"""

from pathlib import Path
from typing import Annotated

import typer
from rich.table import Table

from novel2script.application.cache_migration import CoreCacheMigrationService
from novel2script.application.diagnostics import DoctorService
from novel2script.application.ingest import IngestService
from novel2script.application.status import PipelineStatusService
from novel2script.commands.common import cli_guard, console, load_cli_context, read_guard
from novel2script.infrastructure.project import (
    initialize_project,
    load_state,
)


def register(app: typer.Typer) -> None:
    """注册不调用模型的项目命令。"""

    app.command("init")(cli_guard(init_command))
    app.command("ingest")(cli_guard(ingest_command))
    app.command("status")(read_guard(status_command))
    app.command("doctor")(read_guard(doctor_command))
    # 预演必须零写入，故不让命令包装器提前创建写锁；--apply 由服务层独占加锁。
    app.command("cache-migrate")(read_guard(cache_migrate_command))


def init_command(
    path: Annotated[Path, typer.Argument(help="项目目录。")] = Path("."),
    name: Annotated[
        str | None,
        typer.Option("--name", "-n", help="中文项目名；默认使用目录名。"),
    ] = None,
    force: Annotated[
        bool,
        typer.Option("--force", help="覆盖已有配置；不会删除原著和产物。"),
    ] = False,
) -> None:
    """初始化小说转电影项目。"""

    project_name = name or path.resolve().name
    context = initialize_project(path, project_name, force=force)
    console.print(f"[bold green]项目初始化完成：[/bold green]{context.paths.root}")


def ingest_command(
    source: Annotated[Path, typer.Argument(help="TXT 或 Markdown 原著文件。")],
    force: Annotated[
        bool,
        typer.Option("--force", help="重新导入并覆盖现有本地索引。"),
    ] = False,
) -> None:
    """导入原著并建立章节索引，不调用模型。"""

    context = load_cli_context()
    manifest = IngestService(context).run(source, force=force)
    console.print(
        "[bold green]导入完成：[/bold green]"
        f"{len(manifest.chapters)} 章，{manifest.total_chars:,} 字符，"
        f"编码 {manifest.detected_encoding}"
    )


def status_command() -> None:
    """验证当前依赖链，并给出第一个可执行下一步。"""

    context = load_cli_context()
    state = load_state(context)
    table = Table(title=f"项目状态：{state.project_name}")
    table.add_column("阶段", style="cyan")
    table.add_column("当前状态")
    table.add_column("说明")
    health = PipelineStatusService(context).inspect()
    for stage in health.stages:
        table.add_row(
            stage.label,
            stage.health,
            stage.detail,
        )
    console.print(table)
    console.print(f"[bold]下一步：[/bold]{health.next_command}")


def doctor_command() -> None:
    """检查本地配置、缓存、批准门、字体和依赖链；不访问网络。"""

    context = load_cli_context()
    table = Table(title="Novel2Script 环境诊断")
    table.add_column("项目")
    table.add_column("状态")
    table.add_column("说明")
    checks = DoctorService(context).inspect()
    for check in checks:
        table.add_row(check.label, check.state, check.detail)
    console.print(table)
    for check in checks:
        if check.state != "正常":
            console.print(f"[yellow]{check.label}：[/yellow]{check.detail}")


def cache_migrate_command(
    apply: Annotated[
        bool,
        typer.Option("--apply", help="执行已通过预检的 core-only 迁移。"),
    ] = False,
    reason: Annotated[
        str,
        typer.Option("--reason", help="迁移理由；与 --apply 同时提供才会写入。"),
    ] = "",
) -> None:
    """显式迁移 7f3caa0 的核心缓存；默认仅预演且零写入。"""

    context = load_cli_context()
    service = CoreCacheMigrationService(context)
    result = service.apply(reason) if apply else service.preview()
    table = Table(title="旧核心缓存迁移")
    table.add_column("项目")
    table.add_column("结果")
    table.add_row("迁移 ID", result.migration_id)
    table.add_row("核心产物", f"{len(result.artifacts)} 个")
    table.add_row("保守修复", f"{len(result.repairs)} 项")
    table.add_row("迁移警告", f"{len(result.warnings)} 项")
    table.add_row("排除范围", "、".join(result.excluded_categories))
    table.add_row("审计文件", result.audit_path)
    console.print(table)
    for warning in result.warnings:
        console.print(f"[yellow]警告：[/yellow]{warning}")
    if apply:
        console.print("[bold green]迁移完成。[/bold green]旧逐场缓存和修订链已归档。")
    else:
        console.print(
            '[yellow]当前为预演，未写入任何文件。[/yellow]确认后使用 --apply --reason "迁移原因"。'
        )
