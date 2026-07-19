"""DeepSeek 官方 API 价格表和可复算费用计算。"""

from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal

PRICE_TABLE_VERSION = "deepseek-api-2026-04-24"
PRICE_SOURCE_URL = "https://api-docs.deepseek.com/quick_start/pricing/"
_MILLION = Decimal(1_000_000)
_COST_PRECISION = Decimal("0.00000001")


@dataclass(frozen=True, slots=True)
class TokenPrice:
    """每百万 Token 的美元单价。"""

    cache_hit_input_usd: Decimal
    cache_miss_input_usd: Decimal
    output_usd: Decimal


@dataclass(frozen=True, slots=True)
class UsageCost:
    """一次调用按明确 Token 分类复算的美元费用。"""

    model_id: str
    cache_hit_input_tokens: int
    cache_miss_input_tokens: int
    output_tokens: int
    usd: float
    pricing_version: str = PRICE_TABLE_VERSION
    pricing_source: str = PRICE_SOURCE_URL


_V4_FLASH = TokenPrice(Decimal("0.0028"), Decimal("0.14"), Decimal("0.28"))
_V4_PRO = TokenPrice(Decimal("0.003625"), Decimal("0.435"), Decimal("0.87"))

# 旧名称在 2026-07-24 15:59 UTC 前映射到 V4-Flash；保留计价是为了回算旧指标。
DEEPSEEK_PRICES: dict[str, TokenPrice] = {
    "deepseek-v4-flash": _V4_FLASH,
    "deepseek-v4-pro": _V4_PRO,
    "deepseek-chat": _V4_FLASH,
    "deepseek-reasoner": _V4_FLASH,
}


def calculate_usage_cost(
    model_id: str,
    *,
    input_tokens: int,
    output_tokens: int,
    cache_read_tokens: int = 0,
) -> UsageCost | None:
    """按官方单价计算费用；未知模型返回 ``None``，绝不静默记为零。"""

    price = DEEPSEEK_PRICES.get(model_id)
    if price is None:
        return None
    safe_input = max(0, input_tokens)
    cache_hit = min(safe_input, max(0, cache_read_tokens))
    cache_miss = safe_input - cache_hit
    safe_output = max(0, output_tokens)
    cost = (
        Decimal(cache_hit) * price.cache_hit_input_usd
        + Decimal(cache_miss) * price.cache_miss_input_usd
        + Decimal(safe_output) * price.output_usd
    ) / _MILLION
    return UsageCost(
        model_id=model_id,
        cache_hit_input_tokens=cache_hit,
        cache_miss_input_tokens=cache_miss,
        output_tokens=safe_output,
        usd=float(cost.quantize(_COST_PRECISION, rounding=ROUND_HALF_UP)),
    )
