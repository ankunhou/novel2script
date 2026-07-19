"""真实模型边界之外的重试、解析和指标单元测试。"""

import asyncio
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from novel2script.config import ModelSection, ProcessingSection, RuntimeSettings
from novel2script.domain.base import DomainModel
from novel2script.errors import ModelRequestError
from novel2script.llm.generator import AgnoStructuredGenerator


class Payload(DomainModel):
    value: int


class SequenceAgent:
    def __init__(self, values: list[object]) -> None:
        self.values = values
        self.calls = 0

    async def arun(self, _prompt: str):
        value = self.values[self.calls]
        self.calls += 1
        if isinstance(value, Exception):
            raise value
        if isinstance(value, SimpleNamespace) and hasattr(value, "content"):
            return value
        return SimpleNamespace(content=value, metrics=None)


def test_invalid_structure_is_repaired_and_recorded_once(tmp_path, monkeypatch) -> None:
    generator, metrics = _generator(tmp_path)
    agent = SequenceAgent([{"value": "不是数字"}, {"value": 7}])
    monkeypatch.setattr(generator, "_build_agent", lambda *_args: agent)
    monkeypatch.setattr(generator, "_retry_delay", lambda *_args: 0)

    result = asyncio.run(generator.generate(Payload, system="系统", prompt="请求"))

    assert result.value == 7
    assert agent.calls == 2
    row = json.loads(metrics.read_text(encoding="utf-8"))
    assert row["success"] is True
    assert row["attempts"] == 2


def test_permanent_client_error_does_not_waste_retries(tmp_path, monkeypatch) -> None:
    class Unauthorized(Exception):
        status_code = 401

    generator, metrics = _generator(tmp_path)
    agent = SequenceAgent([Unauthorized("密钥无效")])
    monkeypatch.setattr(generator, "_build_agent", lambda *_args: agent)

    with pytest.raises(ModelRequestError, match="重试无法修复"):
        asyncio.run(generator.generate(Payload, system="系统", prompt="请求"))

    assert agent.calls == 1
    row = json.loads(metrics.read_text(encoding="utf-8"))
    assert row["success"] is False
    assert row["attempts"] == 1


def test_usage_is_priced_from_official_deepseek_table(tmp_path, monkeypatch) -> None:
    generator, metrics = _generator(tmp_path)
    usage = SimpleNamespace(
        input_tokens=2_000_000,
        output_tokens=1_000_000,
        cache_read_tokens=1_000_000,
        total_tokens=3_000_000,
        cost=None,
    )
    agent = SequenceAgent([SimpleNamespace(content={"value": 7}, metrics=usage)])
    monkeypatch.setattr(generator, "_build_agent", lambda *_args: agent)

    asyncio.run(generator.generate(Payload, system="系统", prompt="请求"))

    row = json.loads(metrics.read_text(encoding="utf-8"))
    assert row["cache_miss_tokens"] == 1_000_000
    assert row["cost"] == 1.308625
    assert row["cost_currency"] == "USD"
    assert row["pricing_version"] == "deepseek-api-2026-04-24"


def _generator(tmp_path: Path) -> tuple[AgnoStructuredGenerator, Path]:
    metrics = tmp_path / "metrics.jsonl"
    runtime = RuntimeSettings.model_validate({"DEEPSEEK_API_KEY": "test-token"})
    generator = AgnoStructuredGenerator(
        ModelSection(max_retries=3, retry_base_seconds=0.1),
        ProcessingSection(),
        runtime,
        metrics,
    )
    return generator, metrics
