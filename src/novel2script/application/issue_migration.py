"""把旧问题账本显式归档，并建立不继承模糊身份的新纪元。"""

from datetime import UTC, datetime
from pathlib import Path

from pydantic import ValidationError

from novel2script.application.artifacts import load_current_draft
from novel2script.application.issue_legacy import next_issue_number
from novel2script.application.issues import CURRENT_LEDGER_SCHEMA, IssueLedgerService
from novel2script.domain.cache import ArtifactStamp
from novel2script.domain.quality import QualityPassMode, QualityPassReport
from novel2script.domain.revision import IssueLedger, IssueLedgerRebuildPlan
from novel2script.domain.screenplay import FilmDraft, ReviewIssue, ReviewReport
from novel2script.errors import Novel2ScriptError
from novel2script.infrastructure.cache import (
    artifact_fingerprint,
    fingerprint,
    refresh_stamp,
    stamp_path,
)
from novel2script.infrastructure.json_store import (
    atomic_write_text,
    read_model,
    write_model,
)
from novel2script.infrastructure.locking import project_write_lock
from novel2script.infrastructure.project import ProjectContext

_QUALITY_MODES: tuple[QualityPassMode, ...] = ("dialogue", "actionability", "rhythm")


class IssueLedgerMigrationService:
    """只采纳可证明基于当前草稿的独立专项报告。"""

    def __init__(self, context: ProjectContext, film_number: int) -> None:
        self.context = context
        self.film_number = film_number
        self.ledger = IssueLedgerService(context, film_number)

    def plan(self) -> IssueLedgerRebuildPlan:
        """纯本地预演，不写任何文件。"""

        draft, _, _ = load_current_draft(self.context, self.film_number)
        draft_fingerprint = fingerprint(draft)
        current = self.ledger.load()
        previous_fingerprint = (
            artifact_fingerprint(self.ledger.path) if self.ledger.path.exists() else ""
        )
        reports, warnings = self._adoptable_reports(draft, draft_fingerprint)
        if current.current_epoch > 0 and current.schema_version >= CURRENT_LEDGER_SCHEMA:
            warnings.insert(0, f"账本已经处于新版 epoch {current.current_epoch}，不会重复重建。")
        warnings.append("汇总审查报告可能受旧模糊匹配污染，完整 review 范围不会自动采纳。")
        archive = self._archive_path(previous_fingerprint) if previous_fingerprint else None
        return IssueLedgerRebuildPlan(
            film_number=self.film_number,
            current_draft_fingerprint=draft_fingerprint,
            previous_ledger_fingerprint=previous_fingerprint,
            previous_entry_count=len(current.entries),
            adopted_scopes=[f"quality:{report.mode}" for report in reports],
            adopted_issue_count=sum(len(report.issues) for report in reports),
            archive_path=str(archive) if archive else "",
            warnings=warnings,
        )

    def apply(self, reason: str) -> IssueLedgerRebuildPlan:
        """归档旧账本，建立新 epoch，并采纳当前草稿的专项报告。"""

        if not reason.strip():
            raise Novel2ScriptError("应用问题账本重建必须使用 --reason 记录原因。")
        with project_write_lock(self.context):
            previous = self.ledger.load()
            if previous.current_epoch > 0 and previous.schema_version >= CURRENT_LEDGER_SCHEMA:
                return self._resume_incomplete(previous, reason.strip())
            plan = self.plan()
            self._archive_previous(plan)
            new_ledger = IssueLedger(
                schema_version=CURRENT_LEDGER_SCHEMA,
                film_number=self.film_number,
                current_epoch=max(1, previous.current_epoch + 1),
                next_issue_number=next_issue_number(previous),
                current_draft_fingerprint=plan.current_draft_fingerprint,
                previous_ledger_fingerprint=plan.previous_ledger_fingerprint,
                rebuilt_at=datetime.now(UTC),
                rebuild_reason=reason.strip(),
            )
            write_model(self.ledger.path, new_ledger)
            draft, _, _ = load_current_draft(self.context, self.film_number)
            reports, _ = self._adoptable_reports(draft, plan.current_draft_fingerprint)
            for report in reports:
                issues = [_reset_issue(item, report.mode) for item in report.issues]
                _, new_ledger = self.ledger.reconcile_scope(
                    f"quality:{report.mode}",
                    issues,
                    report.checked_at,
                    plan.current_draft_fingerprint,
                )
            self._materialize_report(new_ledger)
            plan.applied = True
            write_model(self._audit_path(), plan)
            return plan

    def _resume_incomplete(
        self,
        ledger: IssueLedger,
        reason: str,
    ) -> IssueLedgerRebuildPlan:
        """恢复账本已写入、审计尚未落盘的中断迁移。"""

        if self._audit_path().exists():
            raise Novel2ScriptError(
                f"问题账本已经处于 epoch {ledger.current_epoch}，无需重复重建。"
            )
        if not ledger.rebuilt_at or not ledger.rebuild_reason:
            raise Novel2ScriptError("新版问题账本缺少重建来源，拒绝推断恢复。")
        if ledger.rebuild_reason != reason:
            raise Novel2ScriptError("恢复中断的问题账本重建必须使用原始 --reason。")
        archive = self._archive_path(ledger.previous_ledger_fingerprint)
        if (
            not archive.is_file()
            or artifact_fingerprint(archive) != ledger.previous_ledger_fingerprint
        ):
            raise Novel2ScriptError("旧问题账本归档缺失或内容哈希不符，拒绝恢复。")
        draft, _, _ = load_current_draft(self.context, self.film_number)
        draft_fingerprint = fingerprint(draft)
        if ledger.current_draft_fingerprint != draft_fingerprint:
            raise Novel2ScriptError("中断迁移对应的草稿已变化，拒绝恢复。")
        reports, warnings = self._adoptable_reports(draft, draft_fingerprint)
        for report in reports:
            issues = [_reset_issue(item, report.mode) for item in report.issues]
            _, ledger = self.ledger.reconcile_scope(
                f"quality:{report.mode}",
                issues,
                report.checked_at,
                draft_fingerprint,
            )
        self._materialize_report(ledger)
        archived = read_model(archive, IssueLedger)
        warnings.append("汇总审查报告可能受旧模糊匹配污染，完整 review 范围不会自动采纳。")
        plan = IssueLedgerRebuildPlan(
            film_number=self.film_number,
            current_draft_fingerprint=draft_fingerprint,
            previous_ledger_fingerprint=ledger.previous_ledger_fingerprint,
            previous_entry_count=len(archived.entries),
            adopted_scopes=[f"quality:{report.mode}" for report in reports],
            adopted_issue_count=sum(len(report.issues) for report in reports),
            archive_path=str(archive),
            warnings=warnings,
            applied=True,
        )
        write_model(self._audit_path(), plan)
        return plan

    def _adoptable_reports(
        self,
        draft: FilmDraft,
        draft_fingerprint: str,
    ) -> tuple[list[QualityPassReport], list[str]]:
        scene_ids = {scene.scene_id for scene in draft.scenes}
        reports: list[QualityPassReport] = []
        warnings: list[str] = []
        for mode in _QUALITY_MODES:
            path = self.context.paths.artifact(
                "reviews", f"film-{self.film_number:02d}.{mode}.json"
            )
            if not path.exists():
                warnings.append(f"缺少 {mode} 专项报告，不会建立该检查范围。")
                continue
            report = read_model(path, QualityPassReport)
            invalid_ids = {item.scene_id for item in report.issues} - scene_ids
            declared_mismatch = (
                bool(report.draft_fingerprint) and report.draft_fingerprint != draft_fingerprint
            )
            if report.checked_at < draft.generated_at or invalid_ids or declared_mismatch:
                warnings.append(f"{mode} 专项报告无法证明对应当前草稿，已跳过。")
                continue
            if not report.draft_fingerprint:
                warnings.append(f"{mode} 为遗留报告，本次应用会留下显式采纳记录。")
            reports.append(report)
        return reports, warnings

    def _archive_previous(self, plan: IssueLedgerRebuildPlan) -> None:
        if not self.ledger.path.exists() or not plan.archive_path:
            return
        archive = self._archive_path(plan.previous_ledger_fingerprint)
        content = self.ledger.path.read_text(encoding="utf-8")
        if archive.exists() and archive.read_text(encoding="utf-8") != content:
            raise Novel2ScriptError(f"账本归档路径已存在但内容不同：{archive}")
        if not archive.exists():
            atomic_write_text(archive, content)

    def _materialize_report(self, ledger: IssueLedger) -> None:
        if not self.ledger.report_path.exists():
            return
        report = read_model(self.ledger.report_path, ReviewReport)
        report.review_round = max(1, ledger.review_round)
        report.issues = self.ledger.current_issues(ledger)
        report.ledger_epoch = ledger.current_epoch
        report.draft_fingerprint = ledger.current_draft_fingerprint
        report.completed_scopes = self.ledger.completed_scopes(ledger)
        write_model(self.ledger.report_path, report)
        metadata = stamp_path(self.ledger.report_path)
        if not metadata.exists():
            return
        try:
            read_model(metadata, ArtifactStamp)
        except (OSError, ValueError, ValidationError):
            # 遗留审查戳保持过期；fresh review 会写入完整的新协议缓存戳。
            return
        refresh_stamp(self.ledger.report_path)

    def _archive_path(self, previous_fingerprint: str) -> Path:
        return self.context.paths.artifact(
            "reviews",
            "archive",
            f"film-{self.film_number:02d}.issues.{previous_fingerprint[:12]}.json",
        )

    def _audit_path(self) -> Path:
        return self.context.paths.artifact(
            "reviews", f"film-{self.film_number:02d}.issues.rebuild.json"
        )


def _reset_issue(issue: ReviewIssue, mode: QualityPassMode) -> ReviewIssue:
    result = issue.model_copy(deep=True)
    result.issue_id = ""
    result.issue_key = ""
    result.status = "open"
    result.occurrences = 1
    result.origin = f"quality_{mode}"
    result.check_code = ""
    return result
