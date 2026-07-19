"""不依赖模型的逐场连续性状态检查。"""

from novel2script.application.continuity_semantics import (
    change_value_matches,
    duplicate_character_names,
    normalize_key,
    semantically_equal,
    snapshot_has_state,
    state_map,
)
from novel2script.domain.continuity import (
    CharacterSceneState,
    ContinuityFinding,
    ContinuityReport,
    StateChange,
)
from novel2script.domain.screenplay import FilmDraft, ReviewIssue, SceneDraft


class ContinuityChecker:
    """用显式进出场状态发现可复现的前后矛盾。"""

    def check(self, draft: FilmDraft) -> ContinuityReport:
        findings: list[ContinuityFinding] = []
        last_seen: dict[str, tuple[str, CharacterSceneState]] = {}
        for scene in draft.scenes:
            findings.extend(self._check_scene_contract(scene))
            entries = state_map(scene.continuity.entry.characters)
            exits = state_map(scene.continuity.exit.characters)
            if not snapshot_has_state(scene.continuity.entry) or not snapshot_has_state(
                scene.continuity.exit
            ):
                findings.append(
                    _finding(
                        "STATE_MISSING",
                        "error",
                        scene.scene_id,
                        "缺少完整的结构化进出场状态，无法执行确定性连续性检查。",
                    )
                )
            for name, current in entries.items():
                previous = last_seen.get(name)
                if previous:
                    findings.extend(
                        self.compare_states(
                            previous[1],
                            current,
                            previous[0],
                            scene.scene_id,
                        )
                    )
            for name, state in exits.items():
                last_seen[name] = (scene.scene_id, state)
        return ContinuityReport(
            film_number=draft.film_number,
            checked_scenes=len(draft.scenes),
            findings=findings,
        )

    @staticmethod
    def to_review_issues(report: ContinuityReport) -> list[ReviewIssue]:
        """把确定性发现并入统一审查问题生命周期。"""

        return [
            ReviewIssue(
                origin="deterministic",
                check_code=item.code,
                severity=item.severity,
                category="continuity",
                scene_id=item.scene_id,
                description=f"[{item.code}] {item.message}",
                evidence=item.evidence,
                suggested_fix="补齐或修正本场 continuity 的 entry、exit 和 changes，"
                "并让正文与状态变化一致。",
            )
            for item in report.findings
        ]

    def _check_scene_contract(self, scene: SceneDraft) -> list[ContinuityFinding]:
        entry = state_map(scene.continuity.entry.characters)
        exit_states = state_map(scene.continuity.exit.characters)
        findings: list[ContinuityFinding] = []
        findings.extend(_duplicate_findings(scene, "entry"))
        findings.extend(_duplicate_findings(scene, "exit"))
        for change in scene.continuity.changes:
            if change.field in {"time", "fact"}:
                continue
            subject = normalize_key(change.subject)
            before = entry.get(subject)
            after = exit_states.get(subject)
            if before is None or after is None:
                findings.append(
                    _finding(
                        "CHANGE_SUBJECT_MISSING",
                        "warning",
                        scene.scene_id,
                        f"状态变化涉及“{change.subject}”，但其未同时出现在进场和出场状态。",
                    )
                )
                continue
            before_value = _state_value(before, change)
            after_value = _state_value(after, change)
            if (
                change.before
                and before_value
                and not change_value_matches(change.before, before_value, change.field)
            ):
                findings.append(
                    _finding(
                        "CHANGE_BEFORE_MISMATCH",
                        "warning",
                        scene.scene_id,
                        f"{change.subject} 的 {change.field} 变化前值与进场状态不一致。",
                        [
                            f"进场：{_display_state_value(before_value)}",
                            f"变化声明：{change.before}",
                        ],
                    )
                )
            if after_value and not change_value_matches(
                change.after,
                after_value,
                change.field,
            ):
                findings.append(
                    _finding(
                        "CHANGE_AFTER_MISMATCH",
                        "warning",
                        scene.scene_id,
                        f"{change.subject} 的 {change.field} 变化结果未写入出场状态。",
                        [
                            f"出场：{_display_state_value(after_value)}",
                            f"变化声明：{change.after}",
                        ],
                    )
                )
        return findings

    def compare_states(
        self,
        previous: CharacterSceneState,
        current: CharacterSceneState,
        previous_scene: str,
        scene_id: str,
    ) -> list[ContinuityFinding]:
        findings: list[ContinuityFinding] = []
        if previous.alive is False and current.alive is True:
            findings.append(
                _cross_finding(
                    "DEAD_CHARACTER_RETURNS",
                    previous_scene,
                    scene_id,
                    previous.character,
                    "死亡状态",
                    "error",
                )
            )
        findings.extend(
            _changed_without_transition(
                previous,
                current,
                previous_scene,
                scene_id,
                "cultivation",
                "修为",
            )
        )
        findings.extend(
            _changed_without_transition(
                previous,
                current,
                previous_scene,
                scene_id,
                "physical_condition",
                "伤势/身体状态",
            )
        )
        return findings


def _changed_without_transition(
    previous: CharacterSceneState,
    current: CharacterSceneState,
    previous_scene: str,
    scene_id: str,
    field: str,
    label: str,
) -> list[ContinuityFinding]:
    old = getattr(previous, field)
    new = getattr(current, field)
    if old and new and not semantically_equal(old, new, field):
        return [
            _cross_finding(
                f"{field.upper()}_JUMP", previous_scene, scene_id, previous.character, label
            )
        ]
    return []


def _state_value(state: CharacterSceneState, change: StateChange) -> str | list[str]:
    field = "possessions" if change.field == "possession" else change.field
    value = getattr(state, field, "")
    if isinstance(value, list):
        return value
    if isinstance(value, bool):
        return "true" if value else "false"
    return str(value) if value is not None else ""


def _display_state_value(value: str | list[str]) -> str:
    return "、".join(value) if isinstance(value, list) else value


def _duplicate_findings(scene: SceneDraft, boundary: str) -> list[ContinuityFinding]:
    states = getattr(scene.continuity, boundary).characters
    return [
        _finding(
            "DUPLICATE_CHARACTER_STATE",
            "error",
            scene.scene_id,
            f"{boundary} 状态重复记录人物：{name}",
        )
        for name in duplicate_character_names(states)
    ]


def _cross_finding(
    code: str,
    previous_scene: str,
    scene_id: str,
    character: str,
    detail: str,
    severity: str = "warning",
) -> ContinuityFinding:
    return _finding(
        code,
        severity,
        scene_id,
        f"{character} 在相邻出场间发生未说明的{detail}变化。",
        [f"上一出场：{previous_scene}", f"本次出场：{scene_id}"],
        previous_scene,
    )


def _finding(
    code: str,
    severity: str,
    scene_id: str,
    message: str,
    evidence: list[str] | None = None,
    related_scene_id: str = "",
) -> ContinuityFinding:
    return ContinuityFinding(
        code=code,
        severity=severity,
        scene_id=scene_id,
        related_scene_id=related_scene_id,
        message=message,
        evidence=evidence or [],
    )
