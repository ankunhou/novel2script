"""篇幅收敛、结构回退和人工精修命令。"""

import asyncio
from pathlib import Path
from typing import Annotated

import typer

from novel2script.application.convergence import LengthConvergenceService
from novel2script.application.evaluation import QualityEvaluationService
from novel2script.application.manual_edit import ManualSceneEditService
from novel2script.application.replan import SceneCardReplanService
from novel2script.commands.common import (
    build_generator,
    cli_guard,
    console,
    load_cli_context,
    progress,
)
from novel2script.config import load_runtime_settings
from novel2script.domain.evaluation import EvaluationVariant
from novel2script.llm import AgnoStructuredGenerator


def register(app: typer.Typer) -> None:
    app.command("converge")(cli_guard(converge_command))
    app.command("replan-apply")(cli_guard(replan_apply_command))
    app.command("scene-export")(cli_guard(scene_export_command))
    app.command("scene-import")(cli_guard(scene_import_command))
    app.command("quality-eval")(cli_guard(quality_eval_command))


def converge_command(
    film: Annotated[int, typer.Option("--film", min=1, help="电影编号。")] = 1,
    max_rounds: Annotated[
        int,
        typer.Option("--max-rounds", min=0, max=8, help="定向审查修订最大轮数。"),
    ] = 3,
) -> None:
    """按正文确定性时长估算定向修订；结构性不足时生成场景卡提案。"""

    context = load_cli_context()
    result = asyncio.run(
        LengthConvergenceService(context, build_generator(context), progress).run(
            film,
            max_rounds,
        )
    )
    color = "green" if result.status == "converged" else "yellow"
    console.print(f"[bold {color}]{result.message}[/bold {color}]")
    console.print(
        f"正文：{result.initial_minutes:.1f} → {result.final_minutes:.1f} 分钟；"
        f"目标 {result.target_minutes:.1f} 分钟"
    )
    if result.next_command:
        console.print(f"下一步：{result.next_command}")


def replan_apply_command(
    film: Annotated[int, typer.Option("--film", min=1, help="电影编号。")] = 1,
    note: Annotated[str, typer.Option("--note", help="应用提案的人工说明。")] = "",
) -> None:
    """人工应用当前场景卡重规划提案，不自动批准新场景卡。"""

    context = load_cli_context()
    application = SceneCardReplanService(context, None).apply(film, note)
    console.print(
        f"[bold green]已应用重规划提案：[/bold green]第 {film} 部，"
        f"记录 {application.proposal_fingerprint[:10]}"
    )
    console.print(f"下一步：n2s approve-stage scene-cards --film {film}")


def scene_export_command(
    scene: Annotated[str, typer.Argument(help="场景 ID，如 F01-S003。")],
    film: Annotated[int, typer.Option("--film", min=1, help="电影编号。")] = 1,
    output: Annotated[Path | None, typer.Option("--output", help="编辑包输出路径。")] = None,
) -> None:
    """导出带版本基线的单场 JSON 编辑包。"""

    path = ManualSceneEditService(load_cli_context()).export_scene(film, scene, output)
    console.print(f"[bold green]场景已导出：[/bold green]{path}")


def scene_import_command(
    scene: Annotated[str, typer.Argument(help="场景 ID，如 F01-S003。")],
    package: Annotated[Path, typer.Argument(help="人工修改后的 JSON 编辑包。")],
    film: Annotated[int, typer.Option("--film", min=1, help="电影编号。")] = 1,
    note: Annotated[str, typer.Option("--note", help="必填的修改目的和说明。")] = "",
    resolve: Annotated[
        list[str] | None,
        typer.Option("--resolve", help="本次修改处理的问题 ID，可重复。"),
    ] = None,
) -> None:
    """导入人工单场修改，写入版本链并立即重新审查。"""

    context = load_cli_context()
    result = asyncio.run(
        ManualSceneEditService(context, build_generator(context), progress).import_scene(
            film,
            scene,
            package,
            note,
            resolve,
        )
    )
    console.print(
        f"[bold green]人工精修已入链：[/bold green]{result.revision_id}；"
        f"第 {result.review_round} 轮审查共 {result.issue_count} 个问题"
    )
    if result.regressed_issue_ids:
        console.print(
            f"[bold yellow]回归问题：[/bold yellow]{', '.join(result.regressed_issue_ids)}"
        )


def quality_eval_command(
    suite: Annotated[Path | None, typer.Option("--suite", help="金标准评测套件 JSON。")] = None,
    baseline: Annotated[
        Path | None,
        typer.Option("--baseline", help="用于计算分数差的历史评测报告。"),
    ] = None,
) -> None:
    """用真实模型比较金标准场景的模型、温度和 Prompt 版本表现。"""

    context = load_cli_context()
    runtime = load_runtime_settings(context.paths.root)

    def generator_factory(variant: EvaluationVariant) -> AgnoStructuredGenerator:
        model = context.config.model.model_copy(
            update={
                "model_id": variant.model_id,
                "creative_temperature": variant.creative_temperature,
            }
        )
        return AgnoStructuredGenerator(
            model,
            context.config.processing,
            runtime,
            context.paths.artifact("metrics", "llm-calls.jsonl"),
        )

    report, path = asyncio.run(
        QualityEvaluationService(context, generator_factory, progress).run(suite, baseline)
    )
    console.print(f"[bold green]质量评测完成：[/bold green]{path}")
    for item in report.ranking:
        console.print(
            f"{item.variant_label}：{item.average_score:.1f} 分，"
            f"通过 {item.passed_cases}/{item.total_cases}"
        )
