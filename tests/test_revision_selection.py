"""自动修订的问题级别筛选与 CLI 参数契约。"""

from types import SimpleNamespace
from typing import Literal

import pytest
from typer.testing import CliRunner

import novel2script.commands.pipeline as pipeline_commands
from novel2script.application.revision_selection import select_revision_issues
from novel2script.cli import app
from novel2script.domain.screenplay import IssueStatus, ReviewIssue
from novel2script.errors import Novel2ScriptError
from novel2script.infrastructure.project import initialize_project


def test_only_errors_selects_open_and_regressed_errors() -> None:
    issues = [
        _issue("ERR-OPEN", "error", "open", "F01-S001"),
        _issue("ERR-REGRESSED", "error", "regressed", "F01-S002"),
        _issue("ERR-RESOLVED", "error", "resolved", "F01-S003"),
        _issue("WARN-OPEN", "warning", "open", "F01-S001"),
        _issue("INFO-OPEN", "info", "open", "F01-S001"),
    ]

    selected = select_revision_issues(issues, only_errors=True)

    assert {
        scene_id: [issue.issue_id for issue in scene_issues]
        for scene_id, scene_issues in selected.items()
    } == {
        "F01-S001": ["ERR-OPEN"],
        "F01-S002": ["ERR-REGRESSED"],
    }


def test_default_selection_is_unchanged_and_include_info_is_opt_in() -> None:
    issues = [
        _issue("ERROR", "error", "open"),
        _issue("WARNING", "warning", "open"),
        _issue("INFO", "info", "open"),
    ]

    default_ids = [item.issue_id for item in select_revision_issues(issues)["F01-S001"]]
    all_ids = [
        item.issue_id for item in select_revision_issues(issues, include_info=True)["F01-S001"]
    ]

    assert default_ids == ["ERROR", "WARNING"]
    assert all_ids == ["ERROR", "WARNING", "INFO"]


def test_application_rejects_conflicting_severity_filters() -> None:
    with pytest.raises(Novel2ScriptError, match="筛选条件冲突"):
        select_revision_issues([], include_info=True, only_errors=True)


def test_cli_passes_only_errors_to_revision_service(tmp_path, monkeypatch) -> None:
    project = tmp_path / "仅错误修订项目"
    initialize_project(project, "仅错误修订")
    received: dict[str, object] = {}

    class StubRevisionService:
        def __init__(self, *_args: object) -> None:
            pass

        async def run(
            self,
            film_number: int,
            include_info: bool = False,
            force: bool = False,
            only_errors: bool = False,
        ) -> SimpleNamespace:
            received.update(
                film_number=film_number,
                include_info=include_info,
                only_errors=only_errors,
                force=force,
            )
            return SimpleNamespace(scenes=[])

    monkeypatch.setattr(pipeline_commands, "RevisionService", StubRevisionService)
    monkeypatch.setattr(pipeline_commands, "build_generator", lambda _context: object())

    result = CliRunner().invoke(
        app,
        ["--project", str(project), "revise", "--film", "2", "--only-errors"],
    )

    assert result.exit_code == 0
    assert received == {
        "film_number": 2,
        "include_info": False,
        "only_errors": True,
        "force": False,
    }


def test_cli_rejects_only_errors_with_include_info_before_model_setup(
    tmp_path,
    monkeypatch,
) -> None:
    project = tmp_path / "冲突参数项目"
    initialize_project(project, "冲突参数")

    def fail_generator_setup(_context):
        raise AssertionError("冲突参数不应初始化模型")

    monkeypatch.setattr(pipeline_commands, "build_generator", fail_generator_setup)
    result = CliRunner().invoke(
        app,
        [
            "--project",
            str(project),
            "revise",
            "--only-errors",
            "--include-info",
        ],
    )

    assert result.exit_code == 1
    assert "--only-errors 不能与 --include-info 同时使用" in result.stdout


def _issue(
    issue_id: str,
    severity: Literal["info", "warning", "error"],
    status: IssueStatus,
    scene_id: str = "F01-S001",
) -> ReviewIssue:
    return ReviewIssue(
        issue_id=issue_id,
        severity=severity,
        status=status,
        category="continuity",
        scene_id=scene_id,
        description=f"{issue_id} 的测试问题。",
        suggested_fix="修复测试问题。",
    )
