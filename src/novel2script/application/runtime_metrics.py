"""汇总模型调用，并估算剩余调用、Token 和时间。"""

import json
import math

from pydantic import ValidationError

from novel2script.application.analyze import load_source_chunks
from novel2script.application.artifacts import (
    load_current_approved,
    load_current_bible,
    load_current_continuity,
    load_current_draft,
    load_current_outline,
    load_current_review,
    load_optional_current_voice_bible,
)
from novel2script.domain.runtime import RuntimeMetricsSummary
from novel2script.errors import Novel2ScriptError
from novel2script.infrastructure.project import ProjectContext
from novel2script.llm.pricing import PRICE_TABLE_VERSION, calculate_usage_cost

_STALE_ERRORS = (Novel2ScriptError, ValidationError, OSError, UnicodeError)


class RuntimeMetricsService:
    """用已发生调用的均值和未完成产物规模给出透明估算。"""

    def __init__(self, context: ProjectContext) -> None:
        self.context = context

    def summarize(self) -> RuntimeMetricsSummary:
        rows = self._rows()
        successful = [row for row in rows if row.get("success")]
        calls = len(rows)
        average_duration = _average(successful, "duration_seconds", fallback=45.0)
        average_tokens = _average(successful, "total_tokens", fallback=5_000.0)
        remaining = self._estimate_remaining_calls()
        effective_parallelism = min(3, self.context.config.processing.concurrency)
        costs = [_cost(row) for row in rows]
        successful_costs = [
            value
            for row, (value, _) in zip(rows, costs, strict=True)
            if row.get("success") and value is not None
        ]
        estimated_cost_calls = sum(estimated for value, estimated in costs if value is not None)
        priced_calls = sum(value is not None for value, _ in costs)
        average_cost = sum(successful_costs) / len(successful_costs) if successful_costs else None
        return RuntimeMetricsSummary(
            calls=calls,
            successful_calls=len(successful),
            failed_calls=calls - len(successful),
            input_tokens=sum(_integer(row, "input_tokens") for row in rows),
            output_tokens=sum(_integer(row, "output_tokens") for row in rows),
            cache_read_tokens=sum(_integer(row, "cache_read_tokens") for row in rows),
            cache_miss_tokens=sum(
                max(
                    0,
                    _integer(row, "input_tokens") - _integer(row, "cache_read_tokens"),
                )
                for row in rows
            ),
            total_tokens=sum(_integer(row, "total_tokens") for row in rows),
            total_cost=round(sum(value or 0 for value, _ in costs), 6),
            priced_calls=priced_calls,
            estimated_cost_calls=estimated_cost_calls,
            unpriced_calls=calls - priced_calls,
            pricing_version=PRICE_TABLE_VERSION,
            average_duration_seconds=round(average_duration, 2),
            estimated_remaining_calls=remaining,
            estimated_remaining_tokens=round(remaining * average_tokens),
            estimated_remaining_seconds=round(
                remaining * average_duration / max(1, effective_parallelism),
                1,
            ),
            estimated_remaining_cost=(
                round(remaining * average_cost, 6) if average_cost is not None else None
            ),
        )

    def _rows(self) -> list[dict]:
        path = self.context.paths.artifact("metrics", "llm-calls.jsonl")
        if not path.exists():
            return []
        rows: list[dict] = []
        for line in path.read_text(encoding="utf-8").splitlines():
            try:
                value = json.loads(line)
            except json.JSONDecodeError:
                continue
            if isinstance(value, dict):
                rows.append(value)
        return rows

    def _estimate_remaining_calls(self) -> int:
        remaining = 0
        try:
            load_current_bible(self.context)
        except _STALE_ERRORS:
            try:
                chunks = len(load_source_chunks(self.context))
            except _STALE_ERRORS:  # 指标命令不能因尚未导入而失败
                chunks = 0
            remaining += chunks + max(1, math.ceil(chunks / 8)) if chunks else 0
        try:
            approved, _ = load_current_approved(self.context)
        except _STALE_ERRORS:
            return remaining + 1
        film_count = approved.candidate.film_count
        for number in range(1, film_count + 1):
            try:
                outline, _ = load_current_outline(self.context, number)
            except _STALE_ERRORS:
                remaining += 2
                continue
            try:
                draft, _, _ = load_current_draft(self.context, number)
            except _STALE_ERRORS:
                remaining += len(outline.scenes)
                continue
            try:
                load_current_review(self.context, number)
            except _STALE_ERRORS:
                size = sum(len(scene.model_dump_json()) for scene in draft.scenes)
                remaining += max(
                    1,
                    math.ceil(size / self.context.config.processing.reduce_batch_chars),
                )
        if film_count > 1:
            try:
                load_current_continuity(self.context)
            except _STALE_ERRORS:
                remaining += 1
        try:
            voice_bible = load_optional_current_voice_bible(self.context)
        except _STALE_ERRORS:
            voice_bible = None
        if voice_bible is None:
            remaining += 1
        return remaining


def _average(rows: list[dict], key: str, fallback: float) -> float:
    values = [_number(row, key) for row in rows if _number(row, key) > 0]
    return sum(values) / len(values) if values else fallback


def _number(row: dict, key: str) -> float:
    value = row.get(key, 0)
    return float(value) if isinstance(value, (int, float)) else 0.0


def _integer(row: dict, key: str) -> int:
    return int(_number(row, key))


def _cost(row: dict) -> tuple[float | None, bool]:
    """返回费用及其是否由旧记录按当前价格回算。"""

    stored = row.get("cost")
    if row.get("pricing_version") and isinstance(stored, int | float):
        return max(0.0, float(stored)), False
    model = row.get("model")
    if not isinstance(model, str):
        return None, False
    quote = calculate_usage_cost(
        model,
        input_tokens=_integer(row, "input_tokens"),
        output_tokens=_integer(row, "output_tokens"),
        cache_read_tokens=_integer(row, "cache_read_tokens"),
    )
    return (quote.usd, True) if quote is not None else (None, False)
