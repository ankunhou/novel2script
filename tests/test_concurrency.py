"""并发归并和自适应限流测试。"""

import asyncio
import multiprocessing
import time
from pathlib import Path
from typing import Any

from pydantic import BaseModel

from novel2script.application.analyze import AnalyzeService
from novel2script.domain.story import ChapterAnalysis
from novel2script.infrastructure.locking import project_write_lock
from novel2script.infrastructure.project import initialize_project, load_context
from novel2script.llm.control import (
    AdaptiveConcurrencyController,
    is_permanent_request_error,
)
from tests.fakes import FakeGenerator


def _hold_project_lock(root: str, acquired, release) -> None:
    context = load_context(Path(root))
    with project_write_lock(context, timeout_seconds=5):
        acquired.set()
        release.wait(5)


def _measure_project_lock_wait(root: str, ready, entered, result) -> None:
    context = load_context(Path(root))
    started = time.monotonic()
    ready.set()
    with project_write_lock(context, timeout_seconds=5):
        entered.set()
        result.put(time.monotonic() - started)


class ConcurrentFakeGenerator(FakeGenerator):
    """记录测试期间实际重叠的生成调用。"""

    def __init__(self) -> None:
        super().__init__()
        self.active = 0
        self.maximum_active = 0

    async def generate[OutputT: BaseModel](
        self,
        output_type: type[OutputT],
        *,
        system: str,
        prompt: str,
        creative: bool = False,
    ) -> OutputT:
        self.active += 1
        self.maximum_active = max(self.maximum_active, self.active)
        await asyncio.sleep(0.01)
        try:
            return await super().generate(
                output_type,
                system=system,
                prompt=prompt,
                creative=creative,
            )
        finally:
            self.active -= 1


def test_reduction_batches_run_in_parallel(tmp_path) -> None:
    context = initialize_project(tmp_path / "项目", "并发测试")
    generator = ConcurrentFakeGenerator()
    analysis = ChapterAnalysis.model_validate(generator._chapter_analysis())
    batches: list[list[Any]] = [[analysis, analysis] for _ in range(3)]

    results = asyncio.run(AnalyzeService(context, generator)._reduce_round(batches, 1, True))

    assert len(results) == 3
    assert generator.maximum_active == 3


def test_concurrency_halves_and_recovers_after_successes() -> None:
    async def scenario() -> None:
        controller = AdaptiveConcurrencyController(6, 2, recovery_successes=2)
        await controller.record_rate_limit()
        assert controller.snapshot().limit == 3
        await controller.record_success()
        await controller.record_success()
        assert controller.snapshot().limit == 4

    asyncio.run(scenario())


def test_only_non_retryable_client_errors_are_permanent() -> None:
    class HttpError(Exception):
        def __init__(self, status_code: int) -> None:
            self.status_code = status_code

    assert is_permanent_request_error(HttpError(401)) is True
    assert is_permanent_request_error(HttpError(422)) is True
    assert is_permanent_request_error(HttpError(408)) is False
    assert is_permanent_request_error(HttpError(429)) is False
    assert is_permanent_request_error(HttpError(503)) is False


def test_project_write_lock_serializes_processes(tmp_path) -> None:
    context = initialize_project(tmp_path / "锁项目", "跨进程锁")
    processes = multiprocessing.get_context("spawn")
    acquired = processes.Event()
    release = processes.Event()
    ready = processes.Event()
    entered = processes.Event()
    result = processes.Queue()
    holder = processes.Process(
        target=_hold_project_lock,
        args=(str(context.paths.root), acquired, release),
    )
    waiter = processes.Process(
        target=_measure_project_lock_wait,
        args=(str(context.paths.root), ready, entered, result),
    )
    holder.start()
    assert acquired.wait(5)
    waiter.start()
    assert ready.wait(5)
    assert not entered.wait(0.2)
    release.set()
    assert entered.wait(5)
    holder.join(5)
    waiter.join(5)
    assert holder.exitcode == 0
    assert waiter.exitcode == 0
    assert result.get(timeout=1) >= 0.15
