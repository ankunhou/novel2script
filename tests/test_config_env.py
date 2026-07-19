"""运行密钥按最近祖先目录发现。"""

from novel2script.config import load_runtime_settings


def test_env_is_found_in_ancestor_directory(tmp_path) -> None:
    parent = tmp_path / "工作区"
    project = parent / "项目" / "子目录"
    project.mkdir(parents=True)
    (parent / ".env").write_text("DEEPSEEK_API_KEY=ancestor-secret\n", encoding="utf-8")

    settings = load_runtime_settings(project)

    assert settings.deepseek_api_key is not None
    assert settings.deepseek_api_key.get_secret_value() == "ancestor-secret"
