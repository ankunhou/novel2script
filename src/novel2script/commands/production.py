"""人工批准、版本、锁稿、专项检查和制片报告命令。"""

import asyncio
from typing import Annotated, Literal

import typer
from rich.table import Table

from novel2script.application.approval import ApprovalService
from novel2script.application.breakdown import BreakdownService
from novel2script.application.issue_migration import IssueLedgerMigrationService
from novel2script.application.issues import IssueLedgerService
from novel2script.application.lock import ScriptLockService
from novel2script.application.metrics import MetricsService
from novel2script.application.quality import QualityPassService
from novel2script.application.revise import RevisionService
from novel2script.application.runtime_metrics import RuntimeMetricsService
from novel2script.application.voice import VoiceBibleService
from novel2script.commands.common import (
    build_generator,
    cli_guard,
    console,
    load_cli_context,
    progress,
    read_guard,
)
from novel2script.domain.approval import ApprovalStage


def register(app: typer.Typer) -> None:
    """注册专业编剧和交付辅助命令。"""

    app.command("approve-stage")(cli_guard(approve_stage_command))
    app.command("issue-status")(cli_guard(issue_status_command))
    app.command("issue-rebuild")(cli_guard(issue_rebuild_command))
    app.command("revision-history")(read_guard(revision_history_command))
    app.command("revision-diff")(read_guard(revision_diff_command))
    app.command("rollback")(cli_guard(rollback_command))
    app.command("lock")(cli_guard(lock_command))
    app.command("unlock")(cli_guard(unlock_command))
    app.command("voice-bible")(cli_guard(voice_bible_command))
    app.command("quality")(cli_guard(quality_command))
    app.command("metrics")(cli_guard(metrics_command))
    app.command("breakdown")(cli_guard(breakdown_command))


def approve_stage_command(
    stage: Annotated[
        Literal["treatment", "scene-cards", "scene_cards"],
        typer.Argument(help="批准 treatment 或 scene-cards。"),
    ],
    film: Annotated[int, typer.Option("--film", min=1, help="电影编号。")] = 1,
    note: Annotated[str, typer.Option("--note", help="批准备注。")] = "",
) -> None:
    """批准当前 Treatment 或场景卡；内容变化后批准自动失效。"""

    internal_stage: ApprovalStage = (
        "scene_cards" if stage in {"scene-cards", "scene_cards"} else "treatment"
    )
    approval = ApprovalService(load_cli_context()).approve(film, internal_stage, note)
    console.print(
        f"[bold green]已批准：[/bold green]第 {film} 部 {approval.stage}，"
        f"指纹 {approval.artifact_fingerprint[:10]}"
    )


def issue_status_command(
    issue_id: Annotated[str, typer.Argument(help="问题 ID。")],
    status: Annotated[
        Literal["open", "resolved", "accepted", "rejected", "regressed"],
        typer.Argument(help="目标状态。"),
    ],
    film: Annotated[int, typer.Option("--film", min=1, help="电影编号。")] = 1,
) -> None:
    """人工设置问题状态。"""

    issue = IssueLedgerService(load_cli_context(), film).set_status(issue_id, status)
    console.print(f"[bold green]问题已更新：[/bold green]{issue.issue_id} → {issue.status}")


def issue_rebuild_command(
    film: Annotated[int, typer.Option("--film", min=1, help="电影编号。")] = 1,
    apply: Annotated[
        bool,
        typer.Option("--apply", help="归档旧账本并应用新纪元；默认只预演。"),
    ] = False,
    reason: Annotated[
        str,
        typer.Option("--reason", help="应用时必填的人工重建原因。"),
    ] = "",
) -> None:
    """安全预演或应用旧问题账本重建。"""

    service = IssueLedgerMigrationService(load_cli_context(), film)
    plan = service.apply(reason) if apply else service.plan()
    action = "已应用" if plan.applied else "预演"
    console.print(
        f"[bold green]账本重建{action}：[/bold green]第 {film} 部，"
        f"归档 {plan.previous_entry_count} 条，采纳 {plan.adopted_issue_count} 条专项问题。"
    )
    for warning in plan.warnings:
        console.print(f"[yellow]提示：[/yellow]{warning}")
    if not apply:
        console.print('确认后使用 --apply --reason "重建原因"；预演不会写文件。')


def revision_history_command(
    scene: Annotated[str, typer.Argument(help="场景 ID，如 F01-S001。")],
    film: Annotated[int, typer.Option("--film", min=1, help="电影编号。")] = 1,
) -> None:
    """列出场景全部修订和回滚记录。"""

    records = RevisionService(load_cli_context(), None).records(film, scene)
    table = Table(title=f"{scene} 版本历史")
    table.add_column("版本")
    table.add_column("操作")
    table.add_column("时间")
    table.add_column("父版本")
    table.add_column("说明")
    for record in records:
        table.add_row(
            str(record.version),
            record.action,
            record.created_at.astimezone().strftime("%Y-%m-%d %H:%M"),
            record.parent_revision_id or "初稿",
            record.change_summary,
        )
    console.print(table)


def revision_diff_command(
    scene: Annotated[str, typer.Argument(help="场景 ID。")],
    from_version: Annotated[int, typer.Option("--from", min=0, help="起始版本；0 为初稿。")],
    to_version: Annotated[int, typer.Option("--to", min=0, help="目标版本。")],
    film: Annotated[int, typer.Option("--film", min=1, help="电影编号。")] = 1,
) -> None:
    """显示两个场景版本的统一差异。"""

    diff = RevisionService(load_cli_context(), None).diff(
        film,
        scene,
        from_version,
        to_version,
    )
    console.print(diff or "两个版本没有差异。")


def rollback_command(
    scene: Annotated[str, typer.Argument(help="场景 ID。")],
    version: Annotated[int, typer.Option("--version", min=0, help="要恢复的版本。")],
    film: Annotated[int, typer.Option("--film", min=1, help="电影编号。")] = 1,
    note: Annotated[str, typer.Option("--note", help="回滚说明。")] = "",
) -> None:
    """恢复旧场景为一个新的修订版本。"""

    record = RevisionService(load_cli_context(), None).rollback(film, scene, version, note)
    console.print(f"[bold green]回滚完成：[/bold green]{record.revision_id}")


def lock_command(
    film: Annotated[int, typer.Option("--film", min=1, help="电影编号。")] = 1,
    note: Annotated[str, typer.Option("--note", help="锁稿备注。")] = "",
    override_reason: Annotated[
        str,
        typer.Option(
            "--override-reason",
            help="验收未通过时的人工豁免原因；留空则严格拒绝锁稿。",
        ),
    ] = "",
) -> None:
    """人工确认当前剧本为锁定基线。"""

    record = ScriptLockService(load_cli_context()).lock(film, note, override_reason)
    waiver = "（人工豁免）" if record.quality_waived else ""
    console.print(
        f"[bold green]已锁稿{waiver}：[/bold green]第 {film} 部，"
        f"基线 {record.draft_fingerprint[:10]}"
    )


def unlock_command(
    film: Annotated[int, typer.Option("--film", min=1, help="电影编号。")] = 1,
    note: Annotated[str, typer.Option("--note", help="解锁原因。")] = "",
) -> None:
    """解除初稿重生成限制，并记录原因。"""

    ScriptLockService(load_cli_context()).unlock(film, note)
    console.print(f"[bold green]已解锁：[/bold green]第 {film} 部")


def voice_bible_command(
    force: Annotated[bool, typer.Option("--force", help="重新生成人物语言档案。")] = False,
) -> None:
    """建立人物语气、用词、潜台词和关系差异档案。"""

    context = load_cli_context()
    result = asyncio.run(VoiceBibleService(context, build_generator(context), progress).run(force))
    console.print(f"[bold green]人物语言档案完成：[/bold green]{len(result.profiles)} 人")


def quality_command(
    mode: Annotated[
        Literal["dialogue", "actionability", "rhythm"],
        typer.Option("--mode", help="对白、动作可拍性或节奏专项。"),
    ],
    film: Annotated[int, typer.Option("--film", min=1, help="电影编号。")] = 1,
) -> None:
    """运行单一职责的剧本精修检查并写入问题账本。"""

    context = load_cli_context()
    report = asyncio.run(
        QualityPassService(context, build_generator(context), progress).run(film, mode)
    )
    console.print(f"[bold green]专项检查完成：[/bold green]{len(report.issues)} 个问题")


def metrics_command(
    film: Annotated[
        int | None,
        typer.Option("--film", min=1, help="同时计算指定电影的正文篇幅。"),
    ] = None,
) -> None:
    """显示模型用量、剩余估算，并可计算指定电影的确定性篇幅估算。"""

    context = load_cli_context()
    runtime = RuntimeMetricsService(context).summarize()
    console.print(
        f"模型调用 {runtime.calls} 次，累计 {runtime.total_tokens:,} Token；"
        f"预计剩余 {runtime.estimated_remaining_calls} 次 / "
        f"{runtime.estimated_remaining_tokens:,} Token / "
        f"{runtime.estimated_remaining_seconds / 60:.0f} 分钟。"
    )
    estimate_note = (
        f"，预计剩余 ${runtime.estimated_remaining_cost:.4f}"
        if runtime.estimated_remaining_cost is not None
        else ""
    )
    console.print(
        f"累计费用 ${runtime.total_cost:.6f} USD{estimate_note}；"
        f"已计价 {runtime.priced_calls} 次（旧记录回算 {runtime.estimated_cost_calls} 次），"
        f"未计价 {runtime.unpriced_calls} 次。"
    )
    if film is not None:
        report = MetricsService(context).run(film)
        console.print(
            f"[bold green]篇幅报告完成：[/bold green]{report.calculated_minutes:.1f} 分钟，"
            f"{report.estimated_script_pages:.1f} 页，{len(report.findings)} 项预算偏差"
        )


def breakdown_command(
    film: Annotated[int, typer.Option("--film", min=1, help="电影编号。")] = 1,
) -> None:
    """导出场景、角色出场、地点和道具表。"""

    report = BreakdownService(load_cli_context()).run(film)
    console.print(
        f"[bold green]制片拆解完成：[/bold green]{len(report.scenes)} 场，"
        f"{len(report.characters)} 个角色，{len(report.locations)} 个地点"
    )
