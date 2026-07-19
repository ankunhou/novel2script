"""用实际剧本首末场核对跨电影交接。"""

from novel2script.application.continuity_check import ContinuityChecker
from novel2script.application.continuity_semantics import snapshot_has_state, state_map
from novel2script.domain.continuity import ContinuityFinding, ContinuityReport
from novel2script.domain.screenplay import FilmDraft


class SeriesBoundaryChecker:
    """比较上一部最终正文末场与本部正文首场。"""

    def check(self, previous: FilmDraft, current: FilmDraft) -> ContinuityReport:
        previous_scene = previous.scenes[-1]
        current_scene = current.scenes[0]
        exits = state_map(previous_scene.continuity.exit.characters)
        entries = state_map(current_scene.continuity.entry.characters)
        if not snapshot_has_state(previous_scene.continuity.exit) or not snapshot_has_state(
            current_scene.continuity.entry
        ):
            return ContinuityReport(
                film_number=current.film_number,
                checked_scenes=1,
                findings=[
                    ContinuityFinding(
                        code="SERIES_BOUNDARY_STATE_MISSING",
                        severity="error",
                        scene_id=current_scene.scene_id,
                        related_scene_id=previous_scene.scene_id,
                        message=("跨电影交接缺少上一部末场出场状态或本部首场进场状态。"),
                        evidence=[
                            f"上一部末场：{previous_scene.scene_id}",
                            f"本部首场：{current_scene.scene_id}",
                        ],
                    )
                ],
            )
        findings: list[ContinuityFinding] = []
        checker = ContinuityChecker()
        for character in sorted(exits.keys() & entries.keys()):
            compared = checker.compare_states(
                exits[character],
                entries[character],
                previous_scene.scene_id,
                current_scene.scene_id,
            )
            for finding in compared:
                finding.code = f"SERIES_{finding.code}"
                finding.message = f"跨电影边界：{finding.message}"
            findings.extend(compared)
        return ContinuityReport(
            film_number=current.film_number,
            checked_scenes=1,
            findings=findings,
        )
