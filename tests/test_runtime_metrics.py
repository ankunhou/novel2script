"""剩余调用估算必须依据当前依赖链，不能只看文件是否存在。"""

import asyncio

from novel2script.application.analyze import AnalyzeService
from novel2script.application.ingest import IngestService
from novel2script.application.planning import PlanningService
from novel2script.application.runtime_metrics import RuntimeMetricsService
from novel2script.infrastructure.project import initialize_project
from tests.fakes import FakeGenerator


def test_remaining_estimate_counts_stale_upstream_as_unfinished(tmp_path) -> None:
    context = initialize_project(tmp_path / "估算项目", "估算项目")
    source = tmp_path / "原著.txt"
    source.write_text("第一章 出发\n林舟离开故乡。", encoding="utf-8")
    generator = FakeGenerator()
    IngestService(context).run(source)
    asyncio.run(AnalyzeService(context, generator).run())
    asyncio.run(PlanningService(context, generator).run(films=2, runtime=110))
    PlanningService(context).approve("candidate-01")

    context.config.model.model_id = "changed-model"
    summary = RuntimeMetricsService(context).summarize()

    assert summary.estimated_remaining_calls == 3
