"""Typer 本地命令冒烟测试。"""

from typer.testing import CliRunner

from novel2script.application.diagnostics import DoctorService
from novel2script.cli import app
from novel2script.infrastructure.cache import write_stamp
from novel2script.infrastructure.json_store import atomic_write_text
from novel2script.infrastructure.project import initialize_project

runner = CliRunner()


def test_init_ingest_and_status_are_chinese_friendly(tmp_path, monkeypatch) -> None:
    project = tmp_path / "项目"
    source = tmp_path / "小说.txt"
    source.write_text("第一章 开始\n这是中文正文。", encoding="utf-8")

    initialized = runner.invoke(app, ["init", str(project), "--name", "中文项目"])
    assert initialized.exit_code == 0
    assert "项目初始化完成" in initialized.stdout

    monkeypatch.chdir(project)
    ingested = runner.invoke(app, ["ingest", str(source)])
    status = runner.invoke(app, ["status"])
    assert ingested.exit_code == 0
    assert "导入完成" in ingested.stdout
    assert status.exit_code == 0
    assert "中文项目" in status.stdout


def test_global_project_and_split_volume_work_without_chdir(tmp_path) -> None:
    project = tmp_path / "项目"
    source = tmp_path / "小说.txt"
    source.write_text("第一章 开始\n这是中文正文。", encoding="utf-8")
    runner.invoke(app, ["init", str(project), "--name", "显式路径项目"])

    ingested = runner.invoke(app, ["--project", str(project), "ingest", str(source)])
    status = runner.invoke(app, ["--project", str(project), "status"])
    assert ingested.exit_code == 0
    assert status.exit_code == 0
    assert "显式路径项目" in status.stdout

    omnibus = tmp_path / "全集.txt"
    target = tmp_path / "第七卷.txt"
    omnibus.write_text(
        "第六卷 前篇\n内容六\n第七卷 星门\n内容七\n第八卷 后篇\n内容八\n",
        encoding="utf-8",
    )
    split = runner.invoke(
        app,
        ["split-volume", str(omnibus), "--volume", "7", "--output", str(target)],
    )
    assert split.exit_code == 0
    assert "拆卷完成" in split.stdout
    assert "内容七" in target.read_text(encoding="utf-8")


def test_refinement_commands_are_registered() -> None:
    result = runner.invoke(app, ["--help"])

    assert result.exit_code == 0
    for command in (
        "converge",
        "replan-apply",
        "scene-export",
        "scene-import",
        "quality-eval",
    ):
        assert command in result.stdout


def test_run_rejects_invalid_films_before_model_setup(tmp_path) -> None:
    project = tmp_path / "项目"
    runner.invoke(app, ["init", str(project), "--name", "严格参数"])

    result = runner.invoke(app, ["--project", str(project), "run", "--films", "many"])

    assert result.exit_code != 0
    assert "--films 必须是正整数或 auto" in result.stdout


def test_doctor_warns_about_nested_projects(tmp_path) -> None:
    project = tmp_path / "项目"
    nested = project / "output" / "旧项目"
    runner.invoke(app, ["init", str(project), "--name", "根项目"])
    runner.invoke(app, ["init", str(nested), "--name", "旧项目"])

    result = runner.invoke(app, ["--project", str(project), "doctor"])

    assert result.exit_code == 0
    assert "嵌套项目" in result.stdout
    assert "执行命令时请显式使用 --project" in result.stdout


def test_doctor_detects_artifact_content_changed_after_stamp(tmp_path) -> None:
    context = initialize_project(tmp_path / "项目", "缓存诊断")
    artifact = context.paths.artifact("analysis", "sample.json")
    atomic_write_text(artifact, '{"value": 1}\n')
    write_stamp(artifact, "a" * 64, context.config.model.model_id)
    atomic_write_text(artifact, '{"value": 2}\n')

    check = next(item for item in DoctorService(context).inspect() if item.label == "缓存元数据")

    assert check.state == "提醒"
    assert "内容不符 1" in check.detail


def test_doctor_ignores_migrated_cache_archives(tmp_path) -> None:
    context = initialize_project(tmp_path / "项目", "缓存归档诊断")
    active = context.paths.artifact("analysis", "active.json")
    archived = context.paths.artifact("drafts", "film-01", "legacy-core-example-scenes", "old.json")
    archived_stamp = archived.with_suffix(".json.meta.json")
    migration_stamp = context.paths.artifact(
        "migrations", "core-example", "original-stamps", "old.json.meta.json"
    )
    atomic_write_text(active, '{"value": 1}\n')
    write_stamp(active, "a" * 64, context.config.model.model_id)
    atomic_write_text(archived_stamp, "{}\n")
    atomic_write_text(migration_stamp, "{}\n")

    check = next(item for item in DoctorService(context).inspect() if item.label == "缓存元数据")

    assert check.state == "正常"
    assert check.detail == "1 份；损坏 0，内容不符 0，孤立 0"
