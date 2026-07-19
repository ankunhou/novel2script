"""审查批次在进程中断和缓存损坏后的恢复行为。"""

import asyncio
from typing import Any

import pytest
from pydantic import BaseModel

from novel2script.application.analyze import AnalyzeService
from novel2script.application.approval import ApprovalService
from novel2script.application.continuity import ContinuityService
from novel2script.application.draft import DraftService
from novel2script.application.helpers import batch_models
from novel2script.application.ingest import IngestService
from novel2script.application.outline import OutlineService
from novel2script.application.planning import PlanningService
from novel2script.application.review import ReviewService
from novel2script.application.review_batches import ReviewBatchStore
from novel2script.domain.screenplay import ReviewResult
from novel2script.infrastructure.cache import stamp_path
from novel2script.infrastructure.json_store import write_model
from novel2script.infrastructure.project import initialize_project
from novel2script.prompts import COMMON_SYSTEM
from tests.fakes import FakeGenerator


class InterruptingReviewGenerator(FakeGenerator):
    """首次审查的第二批模拟进程中断，随后恢复正常。"""

    def __init__(self) -> None:
        super().__init__()
        self.review_attempts = 0
        self.interrupted = False

    async def generate[OutputT: BaseModel](
        self,
        output_type: type[OutputT],
        *args: Any,
        system: str,
        prompt: str,
        creative: bool = False,
    ) -> OutputT:
        if output_type is ReviewResult:
            self.review_attempts += 1
            if self.review_attempts == 2 and not self.interrupted:
                self.interrupted = True
                raise RuntimeError("模拟审查进程中断")
        return await super().generate(
            output_type,
            system=system,
            prompt=prompt,
            creative=creative,
        )


def test_review_batch_fingerprint_binds_rendered_request(tmp_path) -> None:
    context = initialize_project(tmp_path / "批次指纹项目", "批次指纹项目")
    store = ReviewBatchStore(context, 1)
    first = store.input_fingerprint(COMMON_SYSTEM, "第一批实际 Prompt")
    changed = store.input_fingerprint(COMMON_SYSTEM, "第一批已变化 Prompt")
    store.save(1, first, ReviewResult(overall_assessment="初次结果", issues=[]))

    assert store.load(1, first) is not None
    assert store.load(1, changed) is None


def test_review_resumes_from_completed_model_batch(tmp_path) -> None:
    generator = InterruptingReviewGenerator()
    context, batch_count = _prepared_project(tmp_path, generator)
    store = ReviewBatchStore(context, 1)

    with pytest.raises(RuntimeError, match="模拟审查进程中断"):
        asyncio.run(ReviewService(context, generator).run(1))

    assert store.path(1).is_file()
    assert stamp_path(store.path(1)).is_file()
    assert not context.paths.artifact("reviews", "film-01.json").exists()

    report = asyncio.run(ReviewService(context, generator).run(1))

    assert generator.review_attempts == batch_count + 1
    assert report.overall_assessment.count("结构清楚") == batch_count
    assert len(_batch_artifacts(store)) == batch_count


@pytest.mark.parametrize("damage", ["missing_stamp", "changed_content"])
def test_review_rejects_legacy_or_content_mismatched_batch(tmp_path, damage: str) -> None:
    generator = FakeGenerator()
    context, batch_count = _prepared_project(tmp_path, generator)
    asyncio.run(ReviewService(context, generator).run(1))
    store = ReviewBatchStore(context, 1)
    batch_path = store.path(1)
    calls_before = generator.calls.count("ReviewResult")

    if damage == "missing_stamp":
        stamp_path(batch_path).unlink()
    else:
        write_model(
            batch_path,
            ReviewResult(overall_assessment="被直接改写", issues=[]),
        )
    stale_path = store.path(999)
    write_model(stale_path, ReviewResult(overall_assessment="旧批次", issues=[]))
    context.config.quality.min_runtime_ratio = 0.8

    asyncio.run(ReviewService(context, generator).run(1))

    assert generator.calls.count("ReviewResult") == calls_before + 1
    assert len(_batch_artifacts(store)) == batch_count
    assert not stale_path.exists()


def _prepared_project(tmp_path, generator: FakeGenerator):
    source = tmp_path / "原著.txt"
    source.write_text(
        "第一章 出发\n林舟离开故乡。\n\n第二章 归来\n林舟带着真相回来。",
        encoding="utf-8",
    )
    context = initialize_project(tmp_path / "批次恢复项目", "批次恢复项目")
    context.config.processing.reduce_batch_chars = 1
    IngestService(context).run(source)
    asyncio.run(AnalyzeService(context, generator).run())
    asyncio.run(PlanningService(context, generator).run(films=2, runtime=110))
    PlanningService(context).approve("candidate-01")
    asyncio.run(OutlineService(context, generator).run())
    for film_number in (1, 2):
        ApprovalService(context).approve(film_number, "treatment")
        ApprovalService(context).approve(film_number, "scene_cards")
    asyncio.run(ContinuityService(context, generator).run())
    draft = asyncio.run(DraftService(context, generator).run(1))
    batch_count = len(batch_models(draft.scenes, 1))
    assert batch_count > 1
    return context, batch_count


def _batch_artifacts(store: ReviewBatchStore):
    return [
        path
        for path in store.directory.glob("batch-*.json")
        if not path.name.endswith(".meta.json")
    ]
