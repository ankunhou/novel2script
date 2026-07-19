"""锁稿、解锁及锁定基线审计。"""

from datetime import UTC, datetime
from pathlib import Path

from novel2script.application.artifacts import load_current_review
from novel2script.application.issues import CURRENT_LEDGER_SCHEMA, IssueLedgerService
from novel2script.application.metrics import MetricsService
from novel2script.domain.revision import (
    LockAcceptance,
    ScriptLock,
    ScriptLockHistory,
)
from novel2script.errors import Novel2ScriptError
from novel2script.infrastructure.cache import fingerprint
from novel2script.infrastructure.json_store import read_model, write_model
from novel2script.infrastructure.locking import project_write_lock
from novel2script.infrastructure.project import ProjectContext


class ScriptLockService:
    """锁定后禁止重生成初稿，但允许用版本链进行受控修订。"""

    def __init__(self, context: ProjectContext) -> None:
        self.context = context

    def lock(
        self,
        film_number: int,
        note: str = "",
        override_reason: str = "",
    ) -> ScriptLock:
        with project_write_lock(self.context):
            acceptance = self.evaluate(film_number, persist=True)
            if acceptance.integrity_blockers:
                detail = "；".join(acceptance.integrity_blockers[:6])
                raise Novel2ScriptError(
                    f"第 {film_number} 部未通过锁稿完整性验收：{detail}。"
                    "检查范围和账本谱系不能通过人工豁免绕过。"
                )
            current = self.current(film_number)
            if current and current.active:
                if (
                    current.draft_fingerprint == acceptance.draft_fingerprint
                    and current.acceptance_fingerprint == self._acceptance_key(acceptance)
                ):
                    return current
                raise Novel2ScriptError("剧本已有锁定基线；如需重新锁定，请先解锁。")
            reason = override_reason.strip()
            if not acceptance.passed and not reason:
                detail = "；".join(acceptance.blockers[:6])
                raise Novel2ScriptError(
                    f"第 {film_number} 部未通过锁稿验收：{detail}。"
                    "修复后重新审查，或使用 --override-reason 记录人工豁免原因。"
                )
            record = ScriptLock(
                film_number=film_number,
                locked_at=datetime.now(UTC),
                draft_fingerprint=acceptance.draft_fingerprint,
                acceptance_fingerprint=self._acceptance_key(acceptance),
                quality_waived=not acceptance.passed,
                waiver_reason=reason,
                note=note,
            )
            self._save(record)
            return record

    def unlock(self, film_number: int, note: str = "") -> ScriptLock:
        with project_write_lock(self.context):
            current = self.current(film_number)
            if current is None or not current.active:
                raise Novel2ScriptError(f"第 {film_number} 部当前没有锁稿。")
            current.active = False
            current.unlocked_at = datetime.now(UTC)
            if note:
                current.note = f"{current.note}\n解锁：{note}".strip()
            self._save(current)
            return current

    def current(self, film_number: int) -> ScriptLock | None:
        path = self._current_path(film_number)
        return read_model(path, ScriptLock) if path.exists() else None

    def require_regeneration_allowed(self, film_number: int) -> None:
        current = self.current(film_number)
        if current and current.active:
            raise Novel2ScriptError(
                f"第 {film_number} 部已经锁稿，不能重新生成初稿；"
                "请使用 revise 做受控修订，或先运行 n2s unlock。"
            )

    def require_current(self, film_number: int) -> ScriptLock:
        """确保锁稿仍对应当前正文和当前审查状态。"""

        current = self.current(film_number)
        if current is None or not current.active:
            raise Novel2ScriptError(f"第 {film_number} 部尚未锁稿。")
        acceptance = self.evaluate(film_number)
        if acceptance.integrity_blockers:
            detail = "；".join(acceptance.integrity_blockers[:6])
            raise Novel2ScriptError(
                f"第 {film_number} 部锁稿后的检查完整性已失效：{detail}。"
                "请解锁、补齐检查并重新验收。"
            )
        if current.draft_fingerprint != acceptance.draft_fingerprint:
            raise Novel2ScriptError(f"第 {film_number} 部锁稿后正文已变化，请解锁并重新验收。")
        if current.acceptance_fingerprint != self._acceptance_key(acceptance):
            raise Novel2ScriptError(f"第 {film_number} 部锁稿后审查状态已变化，请解锁并重新验收。")
        return current

    def evaluate(self, film_number: int, *, persist: bool = False) -> LockAcceptance:
        """生成锁稿验收证据；只有真正锁稿时才持久化。"""

        report, draft, _ = load_current_review(self.context, film_number)
        ledger_service = IssueLedgerService(self.context, film_number)
        ledger = ledger_service.load()
        length = MetricsService(self.context).calculate(film_number)
        draft_fingerprint = fingerprint(draft)
        required_scopes = {"review"}
        for mode in ("dialogue", "actionability", "rhythm"):
            if self.context.paths.artifact(
                "reviews", f"film-{film_number:02d}.{mode}.json"
            ).exists():
                required_scopes.add(f"quality:{mode}")
        stale_scopes = ledger_service.stale_scopes(
            draft_fingerprint,
            required_scopes,
            ledger,
        )
        blocking_issues = [
            issue
            for issue in ledger_service.current_issues(ledger)
            if issue.severity == "error" and issue.status in {"open", "regressed"}
        ]
        quality = self.context.config.quality
        runtime_ratio = length.calculated_minutes / length.target_minutes
        integrity_blockers: list[str] = []
        if ledger.current_epoch == 0 or ledger.schema_version < CURRENT_LEDGER_SCHEMA:
            integrity_blockers.append("旧问题账本尚未显式重建为可审计纪元")
        if stale_scopes:
            integrity_blockers.append(f"检查范围缺失或未对应当前草稿：{'、'.join(stale_scopes)}")
        if report.ledger_epoch != ledger.current_epoch:
            integrity_blockers.append("当前审查报告与问题账本纪元不一致")
        if report.draft_fingerprint != draft_fingerprint:
            integrity_blockers.append("当前审查报告未绑定当前草稿指纹")
        completed_scopes = ledger_service.completed_scopes(ledger)
        if set(report.completed_scopes) != set(completed_scopes):
            integrity_blockers.append("当前审查报告与账本检查范围不一致")
        quality_blockers = [
            f"严重问题 {issue.issue_id} 仍为 {issue.status}" for issue in blocking_issues
        ]
        if not quality.min_runtime_ratio <= runtime_ratio <= quality.max_runtime_ratio:
            quality_blockers.append(
                f"正文确定性估算时长 "
                f"{length.calculated_minutes:.1f}/{length.target_minutes:.1f} 分钟，"
                f"比例 {runtime_ratio:.1%} 超出 {quality.min_runtime_ratio:.0%}～"
                f"{quality.max_runtime_ratio:.0%} 验收范围"
            )
        blockers = [*integrity_blockers, *quality_blockers]
        acceptance = LockAcceptance(
            film_number=film_number,
            evaluated_at=datetime.now(UTC),
            draft_fingerprint=draft_fingerprint,
            review_fingerprint=fingerprint(report),
            issue_ledger_fingerprint=fingerprint(ledger),
            ledger_epoch=ledger.current_epoch,
            stale_scopes=stale_scopes,
            integrity_blockers=integrity_blockers,
            length_report_fingerprint=fingerprint(
                length.model_dump(exclude={"calculated_at", "rendered_pdf_pages"})
            ),
            runtime_ratio=runtime_ratio,
            min_runtime_ratio=quality.min_runtime_ratio,
            max_runtime_ratio=quality.max_runtime_ratio,
            blocking_issue_ids=[issue.issue_id for issue in blocking_issues],
            blockers=blockers,
            passed=not blockers,
        )
        if persist:
            with project_write_lock(self.context):
                write_model(self._acceptance_path(film_number), acceptance)
        return acceptance

    def _save(self, record: ScriptLock) -> None:
        write_model(self._current_path(record.film_number), record)
        path = self._history_path(record.film_number)
        history = (
            read_model(path, ScriptLockHistory)
            if path.exists()
            else ScriptLockHistory(film_number=record.film_number)
        )
        history.records.append(record.model_copy(deep=True))
        write_model(path, history)

    def _current_path(self, film_number: int) -> Path:
        return self.context.paths.artifact("locks", f"film-{film_number:02d}.json")

    def _history_path(self, film_number: int) -> Path:
        return self.context.paths.artifact("locks", f"film-{film_number:02d}.history.json")

    def _acceptance_path(self, film_number: int) -> Path:
        return self.context.paths.artifact("locks", f"film-{film_number:02d}.acceptance.json")

    @staticmethod
    def _acceptance_key(acceptance: LockAcceptance) -> str:
        return fingerprint(acceptance.model_dump(exclude={"evaluated_at"}))
