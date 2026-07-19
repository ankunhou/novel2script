"""对白、动作可拍性和节奏的独立专项检查。"""

from datetime import UTC, datetime
from typing import Literal, cast

from novel2script.application.artifacts import load_current_review
from novel2script.application.helpers import ProgressCallback, batch_models, no_progress
from novel2script.application.issues import IssueLedgerService
from novel2script.application.voice import VoiceBibleService
from novel2script.domain.quality import QualityPassMode, QualityPassReport
from novel2script.domain.screenplay import ReviewIssue, ReviewReport, ReviewResult, SceneDraft
from novel2script.infrastructure.cache import fingerprint, refresh_stamp
from novel2script.infrastructure.json_store import write_model
from novel2script.infrastructure.project import ProjectContext
from novel2script.llm import StructuredGenerator
from novel2script.prompts import COMMON_SYSTEM
from novel2script.prompts.quality import quality_pass_prompt


class QualityPassService:
    """把专项发现并入统一问题账本，后续仍使用 revise 定点修复。"""

    def __init__(
        self,
        context: ProjectContext,
        generator: StructuredGenerator,
        progress: ProgressCallback = no_progress,
    ) -> None:
        self.context = context
        self.generator = generator
        self.progress = progress

    async def run(self, film_number: int, mode: QualityPassMode) -> QualityPassReport:
        current_report, draft, _ = load_current_review(self.context, film_number)
        draft_fingerprint = fingerprint(draft)
        scope = f"quality:{mode}"
        voice_bible = VoiceBibleService(self.context).load_optional()
        batches = batch_models(
            draft.scenes,
            self.context.config.processing.reduce_batch_chars,
        )
        assessments: list[str] = []
        raw_issues: list[ReviewIssue] = []
        for index, raw_batch in enumerate(batches, start=1):
            scenes = cast(list[SceneDraft], raw_batch)
            self.progress(f"{_mode_label(mode)}检查 {index}/{len(batches)} 批")
            result = await self.generator.generate(
                ReviewResult,
                system=COMMON_SYSTEM,
                prompt=quality_pass_prompt(mode, scenes, voice_bible),
            )
            valid_ids = {scene.scene_id for scene in scenes}
            for item in result.issues:
                if item.scene_id in valid_ids:
                    item.category = _issue_category(mode)
                    item.origin = f"quality_{mode}"
                    item.check_code = ""
                    raw_issues.append(item)
            assessments.append(result.overall_assessment)
        now = datetime.now(UTC)
        ledger_service = IssueLedgerService(self.context, film_number)
        issues, ledger = ledger_service.reconcile_scope(
            scope,
            raw_issues,
            now,
            draft_fingerprint,
        )
        pass_report = QualityPassReport(
            film_number=film_number,
            mode=mode,
            checked_at=now,
            ledger_epoch=ledger.current_epoch,
            draft_fingerprint=draft_fingerprint,
            scope=scope,
            assessment="\n\n".join(assessments),
            issues=issues,
        )
        write_model(
            self.context.paths.artifact("reviews", f"film-{film_number:02d}.{mode}.json"),
            pass_report,
        )
        updated = ReviewReport(
            film_number=film_number,
            reviewed_at=now,
            review_round=ledger.review_round,
            previous_report_fingerprint=fingerprint(current_report),
            deterministic_issue_count=current_report.deterministic_issue_count,
            overall_assessment=f"{current_report.overall_assessment}\n\n[{_mode_label(mode)}]\n"
            + pass_report.assessment,
            issues=ledger_service.current_issues(ledger),
            ledger_epoch=ledger.current_epoch,
            draft_fingerprint=draft_fingerprint,
            completed_scopes=ledger_service.completed_scopes(ledger),
        )
        report_path = self.context.paths.artifact("reviews", f"film-{film_number:02d}.json")
        write_model(report_path, updated)
        refresh_stamp(report_path)
        return pass_report


def _mode_label(mode: QualityPassMode) -> str:
    return {"dialogue": "对白精修", "actionability": "动作可拍性", "rhythm": "节奏"}[mode]


def _issue_category(
    mode: QualityPassMode,
) -> Literal["dialogue", "actionability", "pacing"]:
    if mode == "dialogue":
        return "dialogue"
    if mode == "actionability":
        return "actionability"
    return "pacing"
