"""连续性归一化、合同完整性与跨电影边界。"""

from datetime import UTC, datetime

import pytest

from novel2script.application.continuity_check import ContinuityChecker
from novel2script.application.continuity_semantics import change_value_matches
from novel2script.application.series_boundary import SeriesBoundaryChecker
from novel2script.domain.screenplay import FilmDraft, SceneDraft


def test_omitted_sets_and_equivalent_phrasing_do_not_create_noise() -> None:
    first = _scene(
        "F01-S001",
        {"physical_condition": "身受重伤"},
        {
            "physical_condition": "身受重伤",
            "alive": False,
            "knowledge": ["已知：父亲主动失踪"],
            "possessions": ["随身木剑"],
            "relationships": ["苏遥：盟友"],
        },
    )
    second = _scene(
        "F01-S002",
        {
            "physical_condition": "伤势严重",
            "knowledge": ["只记录本场新信息"],
            "possessions": ["令牌"],
            "relationships": ["司徒南：师友"],
        },
        {"physical_condition": "重伤"},
    )
    codes = _codes([first, second])
    assert "PHYSICAL_CONDITION_JUMP" not in codes
    assert "KNOWLEDGE_LOST" not in codes
    assert "POSSESSION_DISAPPEARS" not in codes
    assert "RELATIONSHIP_DISAPPEARS" not in codes
    assert "DEAD_CHARACTER_RETURNS" not in codes


@pytest.mark.parametrize(
    ("field", "declared", "actual"),
    [
        ("knowledge", "得知阵眼位置", ["阵眼位置", "孙家设伏"]),
        ("possession", "仙玉、拍卖令牌", ["仙玉", "拍卖令牌", "青衫"]),
        ("relationship", "关系为盟友", ["盟友", "同门"]),
    ],
)
def test_list_change_values_match_declared_members(
    field: str,
    declared: str,
    actual: list[str],
) -> None:
    assert change_value_matches(declared, actual, field)


def test_list_change_values_reject_unrecorded_member() -> None:
    assert not change_value_matches("破障丹", ["仙玉", "拍卖令牌"], "possession")


def test_substrings_do_not_hide_real_state_changes() -> None:
    first = _scene(
        "F01-S001",
        {"cultivation": "筑基", "physical_condition": "重伤"},
        {"cultivation": "筑基", "physical_condition": "重伤"},
    )
    second = _scene(
        "F01-S002",
        {"cultivation": "筑基后期", "physical_condition": "重伤痊愈"},
        {"cultivation": "筑基后期", "physical_condition": "重伤痊愈"},
    )
    codes = _codes([first, second])
    assert "CULTIVATION_JUMP" in codes
    assert "PHYSICAL_CONDITION_JUMP" in codes


def test_empty_contract_is_blocking_and_evidence_index_must_exist() -> None:
    empty = _bare_scene()
    finding = next(
        item
        for item in ContinuityChecker().check(_draft([empty])).findings
        if item.code == "STATE_MISSING"
    )
    assert finding.severity == "error"

    with pytest.raises(ValueError, match="evidence_block=1"):
        SceneDraft.model_validate(
            {
                **_bare_scene().model_dump(),
                "scene_id": "F01-S002",
                "continuity": {
                    "changes": [
                        {
                            "subject": "他",
                            "field": "alive",
                            "after": False,
                            "evidence_block": 1,
                        }
                    ]
                },
            }
        )


@pytest.mark.parametrize("boundary", ["entry", "exit"])
def test_one_sided_continuity_contract_is_blocking(boundary: str) -> None:
    scene = SceneDraft.model_validate(
        {
            **_bare_scene().model_dump(),
            "continuity": {boundary: {"characters": [{"character": "沈砚", "alive": True}]}},
        }
    )
    finding = next(
        item
        for item in ContinuityChecker().check(_draft([scene])).findings
        if item.code == "STATE_MISSING"
    )
    assert finding.severity == "error"


def test_duplicate_character_state_is_blocking() -> None:
    scene = SceneDraft.model_validate(
        {
            **_bare_scene().model_dump(),
            "continuity": {
                "entry": {
                    "characters": [
                        {"character": "沈砚", "alive": True},
                        {"character": " 沈砚 ", "alive": True},
                    ]
                },
                "exit": {"characters": [{"character": "沈砚", "alive": True}]},
            },
        }
    )
    finding = next(
        item
        for item in ContinuityChecker().check(_draft([scene])).findings
        if item.code == "DUPLICATE_CHARACTER_STATE"
    )

    assert finding.severity == "error"


def test_non_character_boundary_facts_count_as_a_filled_contract() -> None:
    scene = SceneDraft.model_validate(
        {
            **_bare_scene().model_dump(),
            "continuity": {
                "entry": {"location": "城门", "time_label": "黄昏"},
                "exit": {
                    "location": "城门",
                    "time_label": "夜",
                    "established_facts": ["城门已关闭"],
                },
            },
        }
    )

    codes = {item.code for item in ContinuityChecker().check(_draft([scene])).findings}
    assert "STATE_MISSING" not in codes


def test_cross_film_boundary_compares_actual_last_and_first_scenes() -> None:
    previous = _draft([_scene("F01-S001", {"alive": True}, {"alive": False})], 1)
    current = _draft([_scene("F02-S001", {"alive": True}, {"alive": True})], 2)

    report = SeriesBoundaryChecker().check(previous, current)
    finding = next(item for item in report.findings if item.code == "SERIES_DEAD_CHARACTER_RETURNS")
    assert finding.severity == "error"
    assert finding.related_scene_id == "F01-S001"


def _codes(scenes: list[SceneDraft]) -> set[str]:
    return {item.code for item in ContinuityChecker().check(_draft(scenes)).findings}


def _draft(scenes: list[SceneDraft], film_number: int = 1) -> FilmDraft:
    return FilmDraft(
        film_number=film_number,
        title="连续性测试",
        generated_at=datetime.now(UTC),
        scenes=scenes,
    )


def _bare_scene() -> SceneDraft:
    return SceneDraft.model_validate(
        {
            "scene_id": "F01-S001",
            "heading": "内景·屋内·夜",
            "summary": "状态测试。",
            "estimated_minutes": 1,
            "blocks": [{"kind": "action", "text": "灯灭了。"}],
        }
    )


def _scene(scene_id: str, entry: dict, exit: dict) -> SceneDraft:
    def state(value: dict) -> dict:
        return {"character": "沈砚", **value}

    return SceneDraft.model_validate(
        {
            **_bare_scene().model_dump(),
            "scene_id": scene_id,
            "continuity": {
                "entry": {"characters": [state(entry)]},
                "exit": {"characters": [state(exit)]},
            },
        }
    )
