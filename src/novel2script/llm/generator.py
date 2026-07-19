"""通过 Agno 和 DeepSeek 生成经过 Pydantic 校验的结果。"""

import asyncio
import random
import warnings
from datetime import UTC, datetime
from pathlib import Path
from time import perf_counter
from typing import Any, Protocol, TypeVar

from agno.agent import Agent
from agno.models.deepseek import DeepSeek
from pydantic import BaseModel, ValidationError

from novel2script.config import ModelSection, ProcessingSection, RuntimeSettings
from novel2script.errors import ModelConfigurationError, ModelOutputError, ModelRequestError
from novel2script.llm.control import (
    AdaptiveConcurrencyController,
    is_permanent_request_error,
    is_rate_limit_error,
)
from novel2script.llm.metrics import LlmCallMetric, LlmMetricsWriter
from novel2script.llm.pricing import calculate_usage_cost

OutputT = TypeVar("OutputT", bound=BaseModel)


class StructuredGenerator(Protocol):
    """应用层依赖的最小模型能力，方便测试和未来替换供应商。"""

    async def generate(
        self,
        output_type: type[OutputT],
        *,
        system: str,
        prompt: str,
        creative: bool = False,
    ) -> OutputT:
        """生成指定 Pydantic 类型。"""


class AgnoStructuredGenerator:
    """DeepSeek 不支持原生 Schema 时使用 JSON Mode 并二次校验。"""

    def __init__(
        self,
        model_config: ModelSection,
        processing_config: ProcessingSection,
        runtime: RuntimeSettings,
        metrics_path: Path,
    ) -> None:
        if runtime.deepseek_api_key is None:
            raise ModelConfigurationError("缺少 DEEPSEEK_API_KEY。请先在环境变量中设置密钥。")
        self.config = model_config
        self.api_key = runtime.deepseek_api_key.get_secret_value()
        self.controller = AdaptiveConcurrencyController(
            processing_config.concurrency,
            processing_config.min_concurrency,
            processing_config.concurrency_recovery_successes,
        )
        self.metrics = LlmMetricsWriter(metrics_path)

    async def generate(
        self,
        output_type: type[OutputT],
        *,
        system: str,
        prompt: str,
        creative: bool = False,
    ) -> OutputT:
        """调用模型；解析失败时携带精简错误进行有限重试。"""

        started_at = datetime.now(UTC).isoformat()
        started = perf_counter()
        usage = self._empty_usage()
        guidance = ""
        last_error: Exception | None = None
        attempts_used = 0
        permanent_error = False
        for attempt in range(1, self.config.max_retries + 1):
            attempts_used = attempt
            agent = self._build_agent(output_type, system, creative)
            current_prompt = prompt + guidance
            try:
                async with self.controller.slot():
                    response = await agent.arun(current_prompt)
                self._collect_usage(response, usage)
                result = self._coerce(output_type, response.content)
                await self.controller.record_success()
            except Exception as error:
                last_error = error
                rate_limited = is_rate_limit_error(error)
                permanent_error = is_permanent_request_error(error)
                if rate_limited:
                    await self.controller.record_rate_limit()
                if permanent_error:
                    break
                if not rate_limited:
                    guidance = self._repair_guidance(error, attempt)
                if attempt < self.config.max_retries:
                    await asyncio.sleep(self._retry_delay(attempt, rate_limited))
                continue
            await self._record_metric(
                started_at,
                output_type,
                attempt,
                perf_counter() - started,
                usage,
            )
            return result
        await self._record_metric(
            started_at,
            output_type,
            attempts_used,
            perf_counter() - started,
            usage,
            last_error,
        )
        if permanent_error:
            raise ModelRequestError(
                f"模型请求被服务端拒绝，重试无法修复：{last_error}"
            ) from last_error
        raise ModelOutputError(
            f"模型在 {attempts_used} 次尝试后仍未返回有效的 {output_type.__name__}：{last_error}"
        ) from last_error

    def _build_agent(
        self,
        output_type: type[OutputT],
        system: str,
        creative: bool,
    ) -> Agent:
        temperature = self.config.creative_temperature if creative else self.config.temperature
        model = DeepSeek(
            id=self.config.model_id,
            api_key=self.api_key,
            base_url=self.config.base_url,
            temperature=temperature,
            timeout=self.config.request_timeout_seconds,
            max_retries=0,
        )
        return Agent(
            model=model,
            instructions=[system, "只返回符合给定结构的 JSON，不要使用 Markdown 代码块。"],
            output_schema=output_type,
            use_json_mode=True,
            parse_response=True,
            telemetry=False,
        )

    @staticmethod
    def _coerce(output_type: type[OutputT], content: object) -> OutputT:
        if isinstance(content, output_type):
            return content
        if isinstance(content, str):
            return output_type.model_validate_json(content)
        return output_type.model_validate(content)

    @staticmethod
    def _repair_guidance(error: Exception, attempt: int) -> str:
        if isinstance(error, ValidationError):
            detail = str(error)[:2_000]
        else:
            detail = f"{type(error).__name__}: {error}"[:1_000]
        return f"\n\n上一次（第 {attempt} 次）输出无效。请重新完整生成。错误摘要：{detail}"

    def _retry_delay(self, attempt: int, rate_limited: bool) -> float:
        multiplier = 2 if rate_limited else 1
        exponential = self.config.retry_base_seconds * 2 ** (attempt - 1)
        return min(60.0, exponential * multiplier * random.uniform(0.75, 1.25))

    @staticmethod
    def _empty_usage() -> dict[str, float]:
        return {
            "input_tokens": 0,
            "output_tokens": 0,
            "cache_read_tokens": 0,
            "total_tokens": 0,
        }

    @staticmethod
    def _collect_usage(response: Any, usage: dict[str, float]) -> None:
        metrics = getattr(response, "metrics", None)
        if metrics is None:
            return
        for field in usage:
            value = getattr(metrics, field, None)
            if isinstance(value, int | float):
                usage[field] += value

    async def _record_metric(
        self,
        started_at: str,
        output_type: type[BaseModel],
        attempts: int,
        duration: float,
        usage: dict[str, float],
        error: Exception | None = None,
    ) -> None:
        snapshot = self.controller.snapshot()
        cost = calculate_usage_cost(
            self.config.model_id,
            input_tokens=int(usage["input_tokens"]),
            output_tokens=int(usage["output_tokens"]),
            cache_read_tokens=int(usage["cache_read_tokens"]),
        )
        metric = LlmCallMetric(
            started_at=started_at,
            model=self.config.model_id,
            output_type=output_type.__name__,
            success=error is None,
            attempts=attempts,
            duration_seconds=round(duration, 3),
            input_tokens=int(usage["input_tokens"]),
            output_tokens=int(usage["output_tokens"]),
            cache_read_tokens=int(usage["cache_read_tokens"]),
            cache_miss_tokens=cost.cache_miss_input_tokens if cost else 0,
            total_tokens=int(usage["total_tokens"]),
            cost=cost.usd if cost else None,
            cost_currency="USD",
            pricing_version=cost.pricing_version if cost else "unpriced",
            pricing_source=cost.pricing_source if cost else "",
            concurrency_limit=snapshot.limit,
            error_type=type(error).__name__ if error else "",
        )
        try:
            await self.metrics.append(metric)
        except OSError as write_error:
            warnings.warn(
                f"模型调用指标写入失败：{write_error}",
                RuntimeWarning,
                stacklevel=2,
            )
