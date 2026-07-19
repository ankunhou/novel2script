"""Novel2Script 的 Typer 入口。"""

from pathlib import Path
from typing import Annotated

import typer

from novel2script import __version__
from novel2script.commands import pipeline, production, project, refinement, run
from novel2script.commands.common import set_project_path

app = typer.Typer(
    name="n2s",
    help="把一部长篇中文小说改编为一部或多部连续电影剧本。",
    no_args_is_help=True,
    add_completion=False,
    pretty_exceptions_show_locals=False,
)


def version_callback(value: bool) -> None:
    """输出版本后立即退出。"""

    if value:
        typer.echo(f"n2s {__version__}")
        raise typer.Exit()


@app.callback()
def main(
    version: bool = typer.Option(
        False,
        "--version",
        callback=version_callback,
        is_eager=True,
        help="显示版本并退出。",
    ),
    project_path: Annotated[
        Path | None,
        typer.Option(
            "--project",
            file_okay=False,
            dir_okay=True,
            resolve_path=True,
            help="项目目录；省略时从当前目录向上查找。",
        ),
    ] = None,
) -> None:
    """中文小说转电影剧本的可恢复工作流。"""

    set_project_path(project_path)


project.register(app)
pipeline.register(app)
production.register(app)
refinement.register(app)
run.register(app)
