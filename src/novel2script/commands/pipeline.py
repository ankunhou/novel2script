"""模型驱动的分析、规划、编剧和审查命令。"""

import asyncio
from pathlib import Path
from typing import Annotated, Literal

import typer
from rich.table import Table

from novel2script.application.analyze import AnalyzeService, load_source_chunks
from novel2script.application.continuity import ContinuityService
from novel2script.application.draft import DraftService
from novel2script.application.export import ExportService
from novel2script.application.outline import OutlineService
from novel2script.application.planning import PlanningService
from novel2script.application.review import ReviewService
from novel2script.application.revise import RevisionService
from novel2script.commands.common import (
    build_generator,
    cli_guard,
    console,
    load_cli_context,
    progress,
    read_guard,
)
from novel2script.domain.adaptation import AdaptationPlan
from novel2script.infrastructure.json_store import read_model


def register(app: typer.Typer) -> None:
    """注册所有流水线命令。"""

    app.command("analyze")(cli_guard(analyze_command))
    app.command("plan")(cli_guard(plan_command))
    app.command("plan-list")(read_guard(plan_list_command))
    app.command("approve")(cli_guard(approve_command))
    app.command("outline")(cli_guard(outline_command))
    app.command("continuity")(cli_guard(continuity_command))
    app.command("draft")(cli_guard(draft_command))
    app.command("review")(cli_guard(review_command))
    app.command("revise")(cli_guard(revise_command))
    app.command("export")(cli_guard(export_command))


def analyze_command(
    force: Annotated[bool, typer.Option("--force", help="忽略缓存重新分析。")] = False,
    dry_run: Annotated[
        bool,
        typer.Option("--dry-run", help="只计算分块数量，不调用模型。"),
    ] = False,
    pilot: Annotated[
        int | None,
        typer.Option(
            "--pilot",
            min=1,
            max=20,
            help="均匀抽样少量分块验证模型，不生成正式故事圣经。",
        ),
    ] = None,
) -> None:
    """分块分析原著并生成故事圣经。"""

    context = load_cli_context()
    if dry_run and pilot is not None:
        raise typer.BadParameter("--dry-run 和 --pilot 不能同时使用。")
    if dry_run:
        chunks = load_source_chunks(context)
        processing = context.config.processing
        console.print(
            f"将分析 [bold]{len(chunks)}[/bold] 个分块，不会调用模型；"
            f"模型并发范围 {processing.min_concurrency}～{processing.concurrency}。"
        )
        return
    service = AnalyzeService(context, build_generator(context), progress)
    if pilot is not None:
        asyncio.run(service.pilot(sample_size=pilot, force=force))
        console.print("[bold green]试运行完成。[/bold green]正式分析状态未改变。")
        return
    bible = asyncio.run(service.run(force=force))
    console.print(
        f"[bold green]故事圣经完成：[/bold green]{len(bible.characters)} 位人物，"
        f"{len(bible.timeline)} 个关键事件"
    )


def plan_command(
    films: Annotated[
        str | None,
        typer.Option("--films", help="电影数量（如 1、2、3）或 auto；默认读取配置。"),
    ] = None,
    runtime: Annotated[
        int | None,
        typer.Option(
            "--runtime",
            help="每部电影目标分钟数；默认读取配置。",
            min=60,
            max=240,
        ),
    ] = None,
    force: Annotated[bool, typer.Option("--force", help="重新生成候选方案。")] = False,
) -> None:
    """生成单部、上下部或多部连续电影候选方案。"""

    selected_films = _parse_films(films)
    if selected_films not in (None, "auto") and not isinstance(selected_films, int):
        raise typer.BadParameter("--films 必须是正整数或 auto。")
    context = load_cli_context()
    service = PlanningService(context, build_generator(context), progress)
    plan = asyncio.run(service.run(films=selected_films, runtime=runtime, force=force))
    console.print(
        f"[bold green]候选方案完成：[/bold green]{len(plan.candidates)} 个；"
        f"推荐 {plan.recommended_candidate_id}"
    )


def plan_list_command() -> None:
    """列出候选方案和推荐理由。"""

    context = load_cli_context()
    plan = read_model(
        context.paths.artifact("plans", "candidates.json"),
        AdaptationPlan,
    )
    table = Table(title="电影改编候选方案")
    table.add_column("ID", style="cyan")
    table.add_column("方案")
    table.add_column("电影数", justify="right")
    table.add_column("评分", justify="right")
    table.add_column("策略")
    for candidate in plan.candidates:
        marker = " ★" if candidate.candidate_id == plan.recommended_candidate_id else ""
        table.add_row(
            candidate.candidate_id + marker,
            candidate.name,
            str(candidate.film_count),
            str(candidate.score),
            candidate.strategy,
        )
    console.print(table)
    console.print(f"[bold]推荐理由：[/bold]{plan.recommendation_reason}")


def approve_command(
    candidate_id: Annotated[str, typer.Argument(help="要批准的 candidate-XX。")],
) -> None:
    """明确批准一个方案，解锁后续编剧阶段。"""

    context = load_cli_context()
    service = PlanningService(context)
    approved = service.approve(candidate_id)
    console.print(
        f"[bold green]已批准：[/bold green]{approved.candidate.name}，"
        f"共 {approved.candidate.film_count} 部"
    )


def outline_command(
    film: Annotated[
        int | None,
        typer.Option("--film", min=1, help="只生成指定电影；默认生成全部。"),
    ] = None,
    force: Annotated[bool, typer.Option("--force", help="重新生成大纲。")] = False,
) -> None:
    """生成 Treatment、Sequence 和场景卡。"""

    context = load_cli_context()
    service = OutlineService(context, build_generator(context), progress)
    outlines = asyncio.run(service.run(film_number=film, force=force))
    console.print(f"[bold green]大纲完成：[/bold green]{len(outlines)} 部电影")


def continuity_command(
    force: Annotated[
        bool,
        typer.Option("--force", help="重新生成系列连续性圣经。"),
    ] = False,
) -> None:
    """跟踪跨电影的人物、线索、知识和道具状态。"""

    context = load_cli_context()
    service = ContinuityService(context, build_generator(context), progress)
    continuity = asyncio.run(service.run(force=force))
    console.print(f"[bold green]连续性圣经完成：[/bold green]{len(continuity.films)} 部电影")


def draft_command(
    film: Annotated[int, typer.Option("--film", min=1, help="电影编号。")] = 1,
    force: Annotated[bool, typer.Option("--force", help="重新生成全部场景。")] = False,
) -> None:
    """按场景顺序生成电影剧本。"""

    context = load_cli_context()
    service = DraftService(context, build_generator(context), progress)
    draft = asyncio.run(service.run(film, force=force))
    console.print(f"[bold green]剧本完成：[/bold green]{len(draft.scenes)} 场")


def review_command(
    film: Annotated[int, typer.Option("--film", min=1, help="电影编号。")] = 1,
    force: Annotated[bool, typer.Option("--force", help="重新审查。")] = False,
) -> None:
    """检查连续性、原著冲突、人物、节奏、对白和格式。"""

    context = load_cli_context()
    service = ReviewService(context, build_generator(context), progress)
    report = asyncio.run(service.run(film, force=force))
    console.print(f"[bold green]审查完成：[/bold green]{len(report.issues)} 个问题")


def revise_command(
    film: Annotated[int, typer.Option("--film", min=1, help="电影编号。")] = 1,
    include_info: Annotated[
        bool,
        typer.Option("--include-info", help="同时处理 info 级建议。"),
    ] = False,
    only_errors: Annotated[
        bool,
        typer.Option("--only-errors", help="仅处理 open 或 regressed 的 error 级问题。"),
    ] = False,
    force: Annotated[bool, typer.Option("--force", help="重新生成修订场景。")] = False,
) -> None:
    """按审查问题定点修订场景。"""

    if only_errors and include_info:
        raise typer.BadParameter("--only-errors 不能与 --include-info 同时使用。")
    context = load_cli_context()
    service = RevisionService(context, build_generator(context), progress)
    draft = asyncio.run(
        service.run(
            film,
            include_info=include_info,
            only_errors=only_errors,
            force=force,
        )
    )
    console.print(f"[bold green]修订完成：[/bold green]剧本共 {len(draft.scenes)} 场")


def export_command(
    film: Annotated[int, typer.Option("--film", min=1, help="电影编号。")] = 1,
    output_format: Annotated[
        Literal["fountain", "markdown", "json", "fdx", "pdf"],
        typer.Option("--format", help="输出格式。"),
    ] = "fountain",
    working: Annotated[
        bool,
        typer.Option("--working", help="显式导出未锁定工作稿，并在文件名标注 working。"),
    ] = False,
) -> None:
    """导出最终交付；未锁稿时只能显式导出工作稿。"""

    context = load_cli_context()
    path: Path = ExportService(context).run(
        film,
        output_format=output_format,
        working=working,
    )
    console.print(f"[bold green]导出完成：[/bold green]{path}")


def _parse_films(value: str | None) -> int | str | None:
    if value is None:
        return None
    normalized = value.strip().lower()
    if normalized == "auto":
        return normalized
    if normalized.isdigit() and int(normalized) > 0:
        return int(normalized)
    raise typer.BadParameter("--films 必须是正整数或 auto。")
