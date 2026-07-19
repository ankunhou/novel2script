"""发布包不得携带原著、密钥和本地生产产物。"""

import os
import re
import tarfile
import tomllib
import zipfile
from pathlib import Path, PurePosixPath

import pytest

ROOT = Path(__file__).parents[1]
SDIST_ONLY_INCLUDE = {
    ".env.example",
    ".gitattributes",
    ".gitignore",
    "CHANGELOG.md",
    "CODE_OF_CONDUCT.md",
    "CONTRIBUTING.md",
    "LICENSE",
    "README.md",
    "SECURITY.md",
    "pyproject.toml",
    "src/novel2script",
    "tests",
    "uv.lock",
}
SENSITIVE_PARTS = {
    ".env",
    ".novel2script",
    "artifacts",
    "docs",
    "novels",
    "output",
    "tmp",
}
SENSITIVE_FILENAMES = {
    "agents.md",
    "会话执行记录.md",
    "本次会话开发复盘.md",
}
SAFE_ENV_PARTS = {".env.example"}


def test_sensitive_paths_are_ignored_and_excluded_from_build() -> None:
    gitignore = (ROOT / ".gitignore").read_text(encoding="utf-8").splitlines()
    configuration = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    excluded = set(configuration["tool"]["hatch"]["build"]["exclude"])
    sdist = configuration["tool"]["hatch"]["build"]["targets"]["sdist"]
    only_included = set(sdist["only-include"])

    assert "novels/" in gitignore
    assert {f"/{name}" for name in SENSITIVE_PARTS} <= excluded
    assert "/AGENTS.md" in excluded
    assert "include" not in sdist
    assert only_included == SDIST_ONLY_INCLUDE
    assert not only_included & (SENSITIVE_PARTS | {"AGENTS.md"})


def test_repository_enforces_lf_line_endings() -> None:
    attributes = (ROOT / ".gitattributes").read_text(encoding="utf-8").splitlines()

    assert "* text=auto eol=lf" in attributes


def test_built_distributions_do_not_contain_sensitive_paths() -> None:
    folder = ROOT / "dist"
    distributions = _distributions_to_audit(
        folder,
        require=os.getenv("N2S_REQUIRE_DIST") == "1",
    )

    for path in distributions:
        names = _archive_names(path)
        leaked = sorted(name for name in names if _is_sensitive(name))
        assert leaked == [], f"{path.name} 包含本地敏感文件：{leaked[:10]}"
        if path.name.endswith(".tar.gz"):
            unexpected = sorted(name for name in names if not _is_allowed_sdist_member(name))
            assert unexpected == [], f"{path.name} 超出 sdist 白名单：{unexpected[:10]}"


def test_current_distribution_selection_requires_pair_and_ignores_old_versions(tmp_path) -> None:
    name, version = _distribution_identity()
    wheel = tmp_path / f"{name}-{version}-py3-none-any.whl"
    sdist = tmp_path / f"{name}-{version}.tar.gz"
    wheel.touch()

    with pytest.raises(AssertionError, match="wheel 和 sdist"):
        _current_distributions(tmp_path)

    sdist.touch()
    (tmp_path / f"{name}-0.0.1-py3-none-any.whl").touch()
    (tmp_path / f"{name}-0.0.1.tar.gz").touch()

    assert _current_distributions(tmp_path) == [wheel, sdist]


def test_distribution_audit_is_skipped_only_when_no_current_build(tmp_path) -> None:
    assert _distributions_to_audit(tmp_path, require=False) == []

    name, version = _distribution_identity()
    wheel = tmp_path / f"{name}-{version}-py3-none-any.whl"
    sdist = tmp_path / f"{name}-{version}.tar.gz"
    wheel.touch()
    sdist.touch()

    assert _distributions_to_audit(tmp_path, require=False) == [wheel, sdist]


def test_required_distribution_missing_fails(tmp_path) -> None:
    with pytest.raises(AssertionError, match="wheel 和 sdist"):
        _distributions_to_audit(tmp_path, require=True)


def test_sensitive_path_recognizes_env_variants() -> None:
    assert _is_sensitive("novel2script-0.2.0/.env")
    assert _is_sensitive("novel2script-0.2.0/.env.local")
    assert _is_sensitive("novel2script-0.2.0/.ENV.production")
    assert not _is_sensitive("novel2script-0.2.0/.env.example")


def test_sensitive_path_recognizes_local_execution_documents() -> None:
    assert _is_sensitive("novel2script-0.2.0/AGENTS.md")
    assert _is_sensitive("novel2script-0.2.0/docs/会话执行记录.md")
    assert _is_sensitive("novel2script-0.2.0/会话执行记录.md")
    assert _is_sensitive("novel2script-0.2.0/本次会话开发复盘.md")


def test_sdist_member_whitelist_is_path_specific() -> None:
    assert _is_allowed_sdist_member("novel2script-0.2.0/README.md")
    assert _is_allowed_sdist_member("novel2script-0.2.0/src/novel2script/cli.py")
    assert _is_allowed_sdist_member("novel2script-0.2.0/tests/test_cli.py")
    assert _is_allowed_sdist_member("novel2script-0.2.0/PKG-INFO")
    assert not _is_allowed_sdist_member("novel2script-0.2.0/AGENTS.md")
    assert not _is_allowed_sdist_member("novel2script-0.2.0/src/private_notes.md")


def _archive_names(path: Path) -> list[str]:
    if path.suffix == ".whl":
        with zipfile.ZipFile(path) as archive:
            return archive.namelist()
    if path.name.endswith(".tar.gz"):
        with tarfile.open(path, "r:gz") as archive:
            return archive.getnames()
    return []


def _current_distributions(folder: Path) -> list[Path]:
    name, version = _distribution_identity()
    wheels = sorted(folder.glob(f"{name}-{version}-*.whl"))
    sdists = [path for path in [folder / f"{name}-{version}.tar.gz"] if path.is_file()]
    if len(wheels) != 1 or len(sdists) != 1:
        raise AssertionError(
            f"发布检查要求当前版本 {version} 同时且各有一个 wheel 和 sdist；"
            f"实际为 wheel={len(wheels)}、sdist={len(sdists)}。"
        )
    return [wheels[0], sdists[0]]


def _distributions_to_audit(folder: Path, *, require: bool) -> list[Path]:
    if not require and not _has_current_distribution(folder):
        return []
    return _current_distributions(folder)


def _has_current_distribution(folder: Path) -> bool:
    name, version = _distribution_identity()
    return any(folder.glob(f"{name}-{version}*"))


def _distribution_identity() -> tuple[str, str]:
    configuration = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    project = configuration["project"]
    normalized_name = re.sub(r"[-_.]+", "_", str(project["name"])).lower()
    return normalized_name, str(project["version"])


def _is_sensitive(name: str) -> bool:
    path = PurePosixPath(name)
    parts = {part.casefold() for part in path.parts}
    if parts & SENSITIVE_PARTS:
        return True
    if path.name.casefold() in SENSITIVE_FILENAMES:
        return True
    return any(part.startswith(".env.") and part not in SAFE_ENV_PARTS for part in parts)


def _is_allowed_sdist_member(name: str) -> bool:
    parts = PurePosixPath(name).parts
    if len(parts) <= 1:
        return True
    relative = PurePosixPath(*parts[1:])
    if relative.as_posix() in {*SDIST_ONLY_INCLUDE - {"src/novel2script", "tests"}, "PKG-INFO"}:
        return True
    return relative == PurePosixPath("src/novel2script") or any(
        relative.is_relative_to(folder)
        for folder in (PurePosixPath("src/novel2script"), PurePosixPath("tests"))
    )
