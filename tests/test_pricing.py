"""DeepSeek 官方价格表与费用回算。"""

import json

from novel2script.application.runtime_metrics import RuntimeMetricsService
from novel2script.infrastructure.project import initialize_project
from novel2script.llm.pricing import PRICE_TABLE_VERSION, calculate_usage_cost


def test_v4_pro_price_separates_cache_hit_miss_and_output() -> None:
    quote = calculate_usage_cost(
        "deepseek-v4-pro",
        input_tokens=2_000_000,
        cache_read_tokens=1_000_000,
        output_tokens=1_000_000,
    )

    assert quote is not None
    assert quote.cache_hit_input_tokens == 1_000_000
    assert quote.cache_miss_input_tokens == 1_000_000
    assert quote.usd == 1.308625
    assert quote.pricing_version == PRICE_TABLE_VERSION


def test_unknown_model_is_explicitly_unpriced() -> None:
    assert (
        calculate_usage_cost(
            "private-model",
            input_tokens=100,
            output_tokens=100,
        )
        is None
    )


def test_runtime_metrics_recalculate_legacy_zero_cost(tmp_path) -> None:
    context = initialize_project(tmp_path / "费用项目", "费用项目")
    path = context.paths.artifact("metrics", "llm-calls.jsonl")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(
            {
                "model": "deepseek-v4-pro",
                "success": True,
                "duration_seconds": 10,
                "input_tokens": 2_000_000,
                "output_tokens": 1_000_000,
                "cache_read_tokens": 1_000_000,
                "total_tokens": 3_000_000,
                "cost": 0.0,
            }
        )
        + "\n",
        encoding="utf-8",
    )

    summary = RuntimeMetricsService(context).summarize()

    assert summary.total_cost == 1.308625
    assert summary.priced_calls == 1
    assert summary.estimated_cost_calls == 1
    assert summary.unpriced_calls == 0
    assert summary.estimated_remaining_cost is not None
