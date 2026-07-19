"""按连续场景批次审查电影剧本。"""

from datetime import UTC, datetime
from pathlib import Path
from typing import cast

from novel2script.application.artifacts import (
    load_current_approved,
    load_current_continuity,
    load_current_draft,
    review_input_fingerprint,
)
from novel2script.application.continuity_check import ContinuityChecker
from novel2script.application.helpers import (
    ProgressCallback,
    batch_models,
    continuity_context_for_film,
    no_progress,
    story_context_for_cards,
)
from novel2script.application.issues import REVIEW_SCOPE, IssueLedgerService
from novel2script.application.metrics import MetricsService
from novel2script.application.review_batches import ReviewBatchStore
from novel2script.application.series_boundary import SeriesBoundaryChecker
from novel2script.domain.screenplay import (
    ReviewIssue,
    ReviewReport,
    ReviewResult,
    SceneDraft,
)
from novel2script.infrastructure.cache import cache_is_current, fingerprint, write_stamp
from novel2script.infrastructure.json_store import read_model, write_model
from novel2script.infrastructure.locking import project_write_lock
from novel2script.infrastructure.project import ProjectContext, mark_stage
from novel2script.llm import StructuredGenerator
from novel2script.prompts import COMMON_SYSTEM
from novel2script.prompts.screenplay import review_prompt


class ReviewService:
    """检查连续性、原著冲突、节奏、对白和格式。"""

    def __init__(
        self,
        context: ProjectContext,
        generator: StructuredGenerator,
        progress: ProgressCallback = no_progress,
    ) -> None:
        self.context = context
        self.generator = generator
        self.progress = progress

    def report_path(self, film_number: int) -> Path:
        return self.context.paths.artifact("reviews", f"film-{film_number:02d}.json")

    async def run(self, film_number: int, force: bool = False) -> ReviewReport:
        """分批审查，避免把整部剧本一次塞入上下文。"""

        path = self.report_path(film_number)
        draft, outline, bible = load_current_draft(self.context, film_number)
        approved, _ = load_current_approved(self.context)
        continuity = (
            load_current_continuity(self.context) if approved.candidate.film_count > 1 else None
        )
        previous_draft = (
            load_current_draft(self.context, film_number - 1)[0] if film_number > 1 else None
        )
        series_context = continuity_context_for_film(continuity, film_number)
        review_fingerprint = review_input_fingerprint(
            self.context,
            outline,
            draft,
            bible,
            previous_draft,
            continuity,
        )
        draft_fingerprint = fingerprint(draft)
        if not force and cache_is_current(path, review_fingerprint):
            ledger = IssueLedgerService(self.context, film_number).load()
            state = ledger.scope_states.get(REVIEW_SCOPE)
            if (
                ledger.current_epoch > 0
                and state is not None
                and state.draft_fingerprint == draft_fingerprint
            ):
                self.progress(f"复用第 {film_number} 部审查报告")
                return read_model(path, ReviewReport)
            self.progress(f"第 {film_number} 部问题账本需要重建完整审查范围")
        raw_batches = batch_models(
            draft.scenes,
            self.context.config.processing.reduce_batch_chars,
        )
        batch_store = ReviewBatchStore(self.context, film_number)
        assessments: list[str] = []
        checker = ContinuityChecker()
        continuity_report = checker.check(draft)
        if previous_draft is not None:
            boundary_report = SeriesBoundaryChecker().check(previous_draft, draft)
            continuity_report.findings.extend(boundary_report.findings)
            write_model(
                self.context.paths.artifact("reviews", f"film-{film_number:02d}.boundary.json"),
                boundary_report,
            )
        write_model(
            self.context.paths.artifact("reviews", f"film-{film_number:02d}.continuity.json"),
            continuity_report,
        )
        metrics_service = MetricsService(self.context)
        length_report = metrics_service.run(film_number)
        length_issues = metrics_service.to_convergence_issues(
            length_report,
            self.context.config.quality.min_runtime_ratio,
            self.context.config.quality.max_runtime_ratio,
        )
        issues: list[ReviewIssue] = [
            *checker.to_review_issues(continuity_report),
            *length_issues,
        ]
        card_by_id = {card.scene_id: card for card in outline.scenes}
        for batch_number, raw_batch in enumerate(raw_batches, start=1):
            scenes = cast(list[SceneDraft], raw_batch)
            self.progress(f"审查第 {batch_number}/{len(raw_batches)} 批场景")
            cards = [card_by_id[scene.scene_id] for scene in scenes]
            story_context = story_context_for_cards(bible, cards)
            if series_context is not None:
                story_context["series_continuity"] = series_context
            prompt = review_prompt(outline, scenes, story_context)
            batch_fingerprint = batch_store.input_fingerprint(COMMON_SYSTEM, prompt)
            result = None if force else batch_store.load(batch_number, batch_fingerprint)
            if result is None:
                result = await self.generator.generate(
                    ReviewResult,
                    system=COMMON_SYSTEM,
                    prompt=prompt,
                )
                batch_store.save(batch_number, batch_fingerprint, result)
            else:
                self.progress(f"复用第 {batch_number}/{len(raw_batches)} 批审查结果")
            valid_ids = {scene.scene_id for scene in scenes}
            assessments.append(result.overall_assessment)
            for issue in result.issues:
                if issue.scene_id in valid_ids:
                    issue.origin = "full_review"
                    issue.check_code = ""
                    issues.append(issue)

        batch_store.finalize(len(raw_batches))
        reviewed_at = datetime.now(UTC)
        with project_write_lock(self.context):
            previous_fingerprint = ""
            if path.exists():
                previous_fingerprint = fingerprint(read_model(path, ReviewReport))
            ledger_service = IssueLedgerService(self.context, film_number)
            _, ledger = ledger_service.reconcile_scope(
                REVIEW_SCOPE,
                issues,
                reviewed_at,
                draft_fingerprint,
            )
            report = ReviewReport(
                film_number=film_number,
                reviewed_at=reviewed_at,
                review_round=ledger.review_round,
                previous_report_fingerprint=previous_fingerprint,
                deterministic_issue_count=len(continuity_report.findings) + len(length_issues),
                overall_assessment="\n\n".join(assessments),
                issues=ledger_service.current_issues(ledger),
                ledger_epoch=ledger.current_epoch,
                draft_fingerprint=draft_fingerprint,
                completed_scopes=ledger_service.completed_scopes(ledger),
            )
            write_model(path, report)
            write_stamp(path, review_fingerprint, self.context.config.model.model_id)
        mark_stage(
            self.context,
            "reviewed",
            path,
            f"第 {film_number} 部发现 {len(issues)} 个问题",
        )
        return report
