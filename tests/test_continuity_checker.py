"""确定性连续性规则回归。"""

from datetime import UTC, datetime

import pytest

from novel2script.application.continuity_check import ContinuityChecker
from novel2script.domain.continuity import StateChange
from novel2script.domain.screenplay import FilmDraft, SceneDraft


def test_detects_high_confidence_return_and_state_jumps_without_set_noise() -> None:
    first = _scene(
        "F01-S001",
        entry={"alive": True, "cultivation": "筑基", "physical_condition": "重伤"},
        exit={
            "alive": False,
            "cultivation": "筑基",
            "physical_condition": "重伤",
            "knowledge": ["密令"],
            "possessions": ["木剑"],
            "relationships": ["苏遥：盟友"],
        },
    )
    second = _scene(
        "F01-S002",
        entry={
            "alive": True,
            "cultivation": "结丹",
            "physical_condition": "完好",
            "knowledge": ["另一条信息"],
            "possessions": ["令牌"],
            "relationships": ["苏遥：敌人"],
        },
        exit={"alive": True, "cultivation": "结丹", "physical_condition": "完好"},
    )
    draft = FilmDraft(
        film_number=1,
        title="连续性测试",
        generated_at=datetime.now(UTC),
        scenes=[first, second],
    )

    report = ContinuityChecker().check(draft)
    codes = {finding.code for finding in report.findings}

    assert "DEAD_CHARACTER_RETURNS" in codes
    assert "CULTIVATION_JUMP" in codes
    assert "PHYSICAL_CONDITION_JUMP" in codes
    assert "KNOWLEDGE_LOST" not in codes
    assert "POSSESSION_DISAPPEARS" not in codes
    assert "RELATIONSHIP_DISAPPEARS" not in codes
    severities = {finding.code: finding.severity for finding in report.findings}
    assert severities["DEAD_CHARACTER_RETURNS"] == "error"
    assert severities["CULTIVATION_JUMP"] == "warning"
    assert severities["PHYSICAL_CONDITION_JUMP"] == "warning"


def test_detects_change_contract_mismatch() -> None:
    scene = SceneDraft.model_validate(
        {
            "scene_id": "F01-S001",
            "heading": "内景·洞府·夜",
            "summary": "沈砚突破封锁。",
            "estimated_minutes": 2,
            "blocks": [{"kind": "action", "text": "灵力骤然翻涌。"}],
            "continuity": {
                "entry": {"characters": [{"character": "沈砚", "cultivation": "筑基"}]},
                "exit": {"characters": [{"character": "沈砚", "cultivation": "筑基"}]},
                "changes": [
                    {
                        "subject": "沈砚",
                        "field": "cultivation",
                        "before": "筑基",
                        "after": "结丹",
                    }
                ],
            },
        }
    )
    draft = FilmDraft(
        film_number=1,
        title="状态合同",
        generated_at=datetime.now(UTC),
        scenes=[scene],
    )

    finding = next(
        item
        for item in ContinuityChecker().check(draft).findings
        if item.code == "CHANGE_AFTER_MISMATCH"
    )
    assert finding.severity == "warning"


@pytest.mark.parametrize(
    ("field", "attribute", "before", "after"),
    [
        ("knowledge", "knowledge", "旧情报", "新情报"),
        ("possession", "possessions", "木剑", "令牌"),
        ("relationship", "relationships", "苏遥：盟友", "苏遥：搭档"),
    ],
)
def test_list_change_contract_accepts_members_of_non_exhaustive_snapshot(
    field: str,
    attribute: str,
    before: str,
    after: str,
) -> None:
    scene = SceneDraft.model_validate(
        {
            "scene_id": "F01-S001",
            "heading": "内景·洞府·夜",
            "summary": "状态改变。",
            "estimated_minutes": 1,
            "blocks": [{"kind": "action", "text": "沈砚收起令牌。"}],
            "continuity": {
                "entry": {"characters": [{"character": "沈砚", attribute: [before, "长期保留项"]}]},
                "exit": {"characters": [{"character": "沈砚", attribute: [after, "长期保留项"]}]},
                "changes": [
                    {
                        "subject": "沈砚",
                        "field": field,
                        "before": before,
                        "after": after,
                    }
                ],
            },
        }
    )

    codes = {item.code for item in ContinuityChecker().check(_draft(scene)).findings}
    assert "CHANGE_BEFORE_MISMATCH" not in codes
    assert "CHANGE_AFTER_MISMATCH" not in codes


def test_change_subject_mismatch_is_warning() -> None:
    scene = SceneDraft.model_validate(
        {
            "scene_id": "F01-S001",
            "heading": "内景·洞府·夜",
            "summary": "状态改变。",
            "estimated_minutes": 1,
            "blocks": [{"kind": "action", "text": "沈砚抬头。"}],
            "continuity": {
                "entry": {"characters": [{"character": "沈砚"}]},
                "exit": {"characters": [{"character": "沈砚"}]},
                "changes": [{"subject": "分身", "field": "alive", "after": False}],
            },
        }
    )

    finding = next(
        item
        for item in ContinuityChecker().check(_draft(scene)).findings
        if item.code == "CHANGE_SUBJECT_MISSING"
    )
    assert finding.severity == "warning"


def test_review_issue_records_deterministic_origin_and_check_code() -> None:
    scene = SceneDraft.model_validate(
        {
            "scene_id": "F01-S001",
            "heading": "内景·洞府·夜",
            "summary": "缺少连续性合同。",
            "estimated_minutes": 1,
            "blocks": [{"kind": "action", "text": "灯灭了。"}],
        }
    )
    report = ContinuityChecker().check(_draft(scene))
    issue = next(
        item
        for item in ContinuityChecker.to_review_issues(report)
        if item.check_code == "STATE_MISSING"
    )

    assert issue.origin == "deterministic"
    assert issue.check_code == "STATE_MISSING"


def test_normalizes_boolean_change_values_but_rejects_complex_values() -> None:
    change = StateChange(
        subject="沈砚",
        field="alive",
        before=True,
        after=False,
    )

    assert change.before == "true"
    assert change.after == "false"
    with pytest.raises(ValueError, match="只有 alive 状态允许使用布尔值"):
        StateChange(subject="沈砚", field="cultivation", after=True)
    with pytest.raises(ValueError):
        StateChange(subject="沈砚", field="alive", after={"alive": True})


def test_boolean_alive_change_matches_scene_state() -> None:
    scene = SceneDraft.model_validate(
        {
            "scene_id": "F01-S001",
            "heading": "外景·战场·夜",
            "summary": "修士战死。",
            "estimated_minutes": 1,
            "blocks": [{"kind": "action", "text": "修士倒地，气息断绝。"}],
            "continuity": {
                "entry": {"characters": [{"character": "修士", "alive": True}]},
                "exit": {"characters": [{"character": "修士", "alive": False}]},
                "changes": [
                    {
                        "subject": "修士",
                        "field": "alive",
                        "before": True,
                        "after": False,
                    }
                ],
            },
        }
    )
    draft = FilmDraft(
        film_number=1,
        title="生死状态",
        generated_at=datetime.now(UTC),
        scenes=[scene],
    )

    codes = {item.code for item in ContinuityChecker().check(draft).findings}
    assert "CHANGE_BEFORE_MISMATCH" not in codes
    assert "CHANGE_AFTER_MISMATCH" not in codes


def _scene(scene_id: str, entry: dict, exit: dict) -> SceneDraft:
    def state(value: dict) -> dict:
        return {"character": "沈砚", **value}

    return SceneDraft.model_validate(
        {
            "scene_id": scene_id,
            "heading": "外景·山门·日",
            "summary": "沈砚出现。",
            "estimated_minutes": 1,
            "blocks": [{"kind": "action", "text": "沈砚走过舷桥。"}],
            "continuity": {
                "entry": {"characters": [state(entry)]},
                "exit": {"characters": [state(exit)]},
            },
        }
    )


def _draft(scene: SceneDraft) -> FilmDraft:
    return FilmDraft(
        film_number=1,
        title="连续性测试",
        generated_at=datetime.now(UTC),
        scenes=[scene],
    )
