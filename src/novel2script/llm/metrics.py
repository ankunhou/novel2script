"""轻量、可追加的模型调用指标记录。"""

import asyncio
import json
from dataclasses import asdict, dataclass
from pathlib import Path


@dataclass(frozen=True, slots=True)
class LlmCallMetric:
    """一次结构化生成调用的安全诊断字段，不包含提示词和密钥。"""

    started_at: str
    model: str
    output_type: str
    success: bool
    attempts: int
    duration_seconds: float
    input_tokens: int
    output_tokens: int
    cache_read_tokens: int
    cache_miss_tokens: int
    total_tokens: int
    cost: float | None
    cost_currency: str
    pricing_version: str
    pricing_source: str
    concurrency_limit: int
    error_type: str = ""


class LlmMetricsWriter:
    """并发安全地写入 JSON Lines，便于长任务持续观察。"""

    def __init__(self, path: Path) -> None:
        self.path = path
        self._lock = asyncio.Lock()

    async def append(self, metric: LlmCallMetric) -> None:
        """追加一条完整记录。"""

        line = json.dumps(asdict(metric), ensure_ascii=False, separators=(",", ":"))
        async with self._lock:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with self.path.open("a", encoding="utf-8", newline="\n") as stream:
                stream.write(line + "\n")
