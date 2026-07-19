# 贡献指南

感谢你改进 Novel2Script。提交代码前，请先在 Issue 中说明较大的功能或架构变更，避免重复工作。

## 开发环境

- Python 3.12 或 3.13
- [uv](https://docs.astral.sh/uv/)
- Windows、macOS 或 Linux

```powershell
uv sync --locked --all-groups
uv run n2s --help
```

## 开发约束

- 用户可见文本、文档和错误提示优先使用自然简体中文，文件统一为 UTF-8。
- CLI 只负责交互，领域、应用、模型与基础设施逻辑保持分层。
- 单个 Python 文件不得超过 300 行；超出前先拆分模块。
- 模型阶段必须保留结构化类型边界、内容指纹缓存和可恢复产物。
- 测试不得依赖真实小说、私有生成物、个人路径或在线模型；集成测试必须显式标记。
- 不得提交 API Key、`.env`、原著、模型输入、生成剧本或内部执行记录。

## 提交前检查

```powershell
uv lock --check
uv run ruff check .
uv run ruff format --check .
uv run mypy src
uv run pytest --cov=novel2script --cov-branch --cov-report=term-missing
uv build
$env:N2S_REQUIRE_DIST="1"
uv run pytest tests/test_packaging.py
```

请保持提交范围单一、提交信息清晰，并为行为变化补充测试和文档。Pull Request 应说明动机、
实现方式、验证结果及兼容性影响。
