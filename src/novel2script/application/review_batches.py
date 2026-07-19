"""审查模型批次的可恢复缓存。"""

import re
from pathlib import Path

from novel2script.domain.screenplay import ReviewResult
from novel2script.infrastructure.cache import (
    cache_is_current,
    generation_fingerprint,
    stamp_path,
    write_stamp,
)
from novel2script.infrastructure.json_store import read_model, write_model
from novel2script.infrastructure.project import ProjectContext

REVIEW_BATCH_VERSION = "review-batch-v1-rendered-prompt"
_BATCH_ARTIFACT = re.compile(r"batch-\d+\.json(?:\.meta\.json)?")


class ReviewBatchStore:
    """按电影和序号保存模型原始审查结果，供中断后续跑。"""

    def __init__(self, context: ProjectContext, film_number: int) -> None:
        self.context = context
        self.directory = context.paths.artifact(
            "reviews",
            "batches",
            f"film-{film_number:02d}",
        )

    def input_fingerprint(self, system: str, prompt: str) -> str:
        """绑定实际请求内容、输出 Schema 和模型配置。"""

        return generation_fingerprint(
            ReviewResult,
            REVIEW_BATCH_VERSION,
            system,
            prompt,
            self.context.config.model,
        )

    def path(self, batch_number: int) -> Path:
        return self.directory / f"batch-{batch_number:03d}.json"

    def load(self, batch_number: int, input_fingerprint: str) -> ReviewResult | None:
        """仅复用输入指纹和落盘内容都通过校验的批次。"""

        path = self.path(batch_number)
        if not cache_is_current(path, input_fingerprint):
            return None
        try:
            return read_model(path, ReviewResult)
        except (OSError, ValueError):
            return None

    def save(
        self,
        batch_number: int,
        input_fingerprint: str,
        result: ReviewResult,
    ) -> None:
        path = self.path(batch_number)
        write_model(path, result)
        write_stamp(
            path,
            input_fingerprint,
            self.context.config.model.model_id,
        )

    def finalize(self, batch_count: int) -> None:
        """成功合并后只保留当前分批方案对应的审计产物。"""

        expected: set[Path] = set()
        for batch_number in range(1, batch_count + 1):
            path = self.path(batch_number)
            expected.update((path, stamp_path(path)))
        if not self.directory.is_dir():
            return
        for candidate in self.directory.iterdir():
            if (
                candidate.is_file()
                and _BATCH_ARTIFACT.fullmatch(candidate.name)
                and candidate not in expected
            ):
                candidate.unlink()
