"""生成正文篇幅、确定性时长估算与预算偏差报告。"""

from novel2script.application.artifacts import load_current_draft
from novel2script.application.length_estimation import calculate_length
from novel2script.domain.metrics import (
    FilmLengthReport,
)
from novel2script.domain.screenplay import ReviewIssue
from novel2script.infrastructure.json_store import atomic_write_text, write_model
from novel2script.infrastructure.project import ProjectContext


class MetricsService:
    """生成不依赖模型自报分钟数的确定性报告。"""

    def __init__(self, context: ProjectContext) -> None:
        self.context = context

    def run(self, film_number: int) -> FilmLengthReport:
        """计算并持久化篇幅报告。"""

        report = self.calculate(film_number)
        self._persist(report)
        return report

    def calculate(self, film_number: int) -> FilmLengthReport:
        """只读计算篇幅，供 status/doctor/锁稿复核使用。"""

        draft, outline, _ = load_current_draft(self.context, film_number)
        return calculate_length(draft, outline, self.context.config.estimation)

    def _persist(self, report: FilmLengthReport) -> None:
        write_model(
            self.context.paths.artifact(
                "metrics",
                f"film-{report.film_number:02d}.length.json",
            ),
            report,
        )
        self._write_markdown(report)

    def update_pdf_pages(self, report: FilmLengthReport, page_count: int) -> None:
        """把实际渲染页数回写到同一份报告。"""

        report.rendered_pdf_pages = page_count
        self._persist(report)

    @staticmethod
    def to_review_issues(report: FilmLengthReport) -> list[ReviewIssue]:
        cards = {scene.scene_id: scene for scene in report.scenes}
        first_scene = report.scenes[0].scene_id if report.scenes else ""
        issues: list[ReviewIssue] = []
        for finding in report.findings:
            scene_id = finding.scope_id if finding.scope == "scene" else first_scene
            evidence = [
                f"确定性估算时长：{finding.calculated_minutes:.1f} 分钟",
                f"目标时长：{finding.target_minutes:.1f} 分钟",
            ]
            if finding.scope == "scene" and finding.scope_id in cards:
                metric = cards[finding.scope_id]
                evidence.append(f"排版估算：{metric.script_pages:.1f} 页")
            issues.append(
                ReviewIssue(
                    origin="deterministic",
                    check_code=finding.code,
                    severity=finding.severity,
                    category="pacing",
                    scene_id=scene_id,
                    description=f"[{finding.code}] {finding.message}",
                    evidence=evidence,
                    suggested_fix="增删可拍动作、有效对白或场景节拍，使正文篇幅回到批准预算。",
                )
            )
        return issues

    @staticmethod
    def to_convergence_issues(
        report: FilmLengthReport,
        min_ratio: float,
        max_ratio: float,
    ) -> list[ReviewIssue]:
        """全片偏离时把问题落实到所有未达预算的具体场景。"""

        issues = MetricsService.to_review_issues(report)
        covered = {
            issue.scene_id
            for issue in issues
            if issue.category == "pacing" and issue.description.startswith("[SCENE_RUNTIME_")
        }
        film_ratio = report.calculated_minutes / report.target_minutes
        direction = "short" if film_ratio < min_ratio else "long" if film_ratio > max_ratio else ""
        for scene in report.scenes:
            ratio = scene.calculated_minutes / scene.target_minutes
            mismatched = (direction == "short" and ratio < min_ratio) or (
                direction == "long" and ratio > max_ratio
            )
            if not mismatched or scene.scene_id in covered:
                continue
            label = "不足" if direction == "short" else "超出"
            code = "SCENE_RUNTIME_SHORT" if direction == "short" else "SCENE_RUNTIME_LONG"
            issues.append(
                ReviewIssue(
                    origin="deterministic",
                    check_code=code,
                    severity="warning",
                    category="pacing",
                    scene_id=scene.scene_id,
                    description=f"[{code}] {scene.scene_id} 的正文确定性估算时长{label}场景预算。",
                    evidence=[
                        f"确定性估算时长：{scene.calculated_minutes:.1f} 分钟",
                        f"目标时长：{scene.target_minutes:.1f} 分钟",
                        f"排版估算：{scene.script_pages:.1f} 页",
                    ],
                    suggested_fix="按场景目标补足或压缩冲突、行动、关系节拍和有效对白。",
                )
            )
        return issues

    def _write_markdown(self, report: FilmLengthReport) -> None:
        path = self.context.paths.output / "reports" / f"film-{report.film_number:02d}-length.md"
        path.parent.mkdir(parents=True, exist_ok=True)
        lines = [
            f"# 《{report.title}》篇幅与时长报告",
            "",
            f"- 目标时长：{report.target_minutes:.1f} 分钟",
            f"- 正文确定性估算时长：{report.calculated_minutes:.1f} 分钟",
            f"- 估算版本：{report.calculation_version}",
            f"- 对白速率：{report.estimation_profile.dialogue_chars_per_second:.1f} 字/秒",
            f"- 动作速率：{report.estimation_profile.action_chars_per_second:.1f} 字/秒",
            f"- 标准每页行数：{report.estimation_profile.lines_per_page}",
            f"- 模型自报合计：{report.model_estimated_minutes:.1f} 分钟",
            f"- 标准排版估算：{report.estimated_script_pages:.1f} 页",
            f"- PDF 实际页数（含标题页）：{report.rendered_pdf_pages or '尚未导出'}",
            f"- 预算问题：{len(report.findings)} 项",
            "",
            "| 场景 | 段落 | 确定性估算分钟 | 模型分钟 | 目标分钟 | 估算页数 |",
            "|---|---:|---:|---:|---:|---:|",
        ]
        for scene in report.scenes:
            lines.append(
                f"| {scene.scene_id} | {scene.sequence_number} | "
                f"{scene.calculated_minutes:.2f} | {scene.model_estimated_minutes:.2f} | "
                f"{scene.target_minutes:.2f} | {scene.script_pages:.2f} |"
            )
        atomic_write_text(path, "\n".join(lines) + "\n", newline="\n")
