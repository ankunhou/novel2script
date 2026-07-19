"""模型请求的动态并发控制和限流识别。"""

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class ConcurrencySnapshot:
    """用于诊断记录的并发状态快照。"""

    limit: int
    in_flight: int


class AdaptiveConcurrencyController:
    """遇到限流时快速降载，稳定成功后逐步恢复。"""

    def __init__(self, maximum: int, minimum: int, recovery_successes: int) -> None:
        self.maximum = maximum
        self.minimum = minimum
        self.recovery_successes = recovery_successes
        self._limit = maximum
        self._in_flight = 0
        self._successes = 0
        self._condition = asyncio.Condition()

    @asynccontextmanager
    async def slot(self) -> AsyncIterator[None]:
        """等待一个当前允许的请求槽位。"""

        async with self._condition:
            await self._condition.wait_for(lambda: self._in_flight < self._limit)
            self._in_flight += 1
        try:
            yield
        finally:
            async with self._condition:
                self._in_flight -= 1
                self._condition.notify_all()

    async def record_success(self) -> None:
        """累计稳定成功次数，并一次只恢复一个并发槽位。"""

        async with self._condition:
            if self._limit >= self.maximum:
                self._successes = 0
                return
            self._successes += 1
            if self._successes >= self.recovery_successes:
                self._limit += 1
                self._successes = 0
                self._condition.notify_all()

    async def record_rate_limit(self) -> None:
        """429 时将当前上限减半，但不低于安全下限。"""

        async with self._condition:
            self._limit = max(self.minimum, self._limit // 2)
            self._successes = 0

    def snapshot(self) -> ConcurrencySnapshot:
        """返回无需等待的近似状态，仅用于指标。"""

        return ConcurrencySnapshot(limit=self._limit, in_flight=self._in_flight)


def is_rate_limit_error(error: Exception) -> bool:
    """兼容 OpenAI SDK、HTTP 客户端和包装异常的 429 判断。"""

    current: BaseException | None = error
    visited: set[int] = set()
    while current is not None and id(current) not in visited:
        visited.add(id(current))
        status_code = getattr(current, "status_code", None)
        response = getattr(current, "response", None)
        if status_code == 429 or getattr(response, "status_code", None) == 429:
            return True
        name = type(current).__name__.lower()
        message = str(current).lower()
        if "ratelimit" in name or "rate limit" in message or "too many requests" in message:
            return True
        current = current.__cause__ or current.__context__
    return False


def is_permanent_request_error(error: Exception) -> bool:
    """识别重试无法修复的 HTTP 4xx；超时、冲突与限流仍允许重试。"""

    retryable = {408, 409, 425, 429}
    current: BaseException | None = error
    visited: set[int] = set()
    while current is not None and id(current) not in visited:
        visited.add(id(current))
        status_code = getattr(current, "status_code", None)
        response = getattr(current, "response", None)
        response_code = getattr(response, "status_code", None)
        for value in (status_code, response_code):
            if isinstance(value, int) and 400 <= value < 500:
                return value not in retryable
        current = current.__cause__ or current.__context__
    return False
