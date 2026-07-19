"""项目结构约束测试。"""

from pathlib import Path


def test_python_files_do_not_exceed_300_lines() -> None:
    root = Path(__file__).parents[1]
    oversized = {
        str(path.relative_to(root)): len(path.read_text(encoding="utf-8").splitlines())
        for folder in (root / "src", root / "tests")
        for path in folder.rglob("*.py")
        if len(path.read_text(encoding="utf-8").splitlines()) > 300
    }
    assert oversized == {}
