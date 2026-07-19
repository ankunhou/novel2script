"""连续性状态的保守归一化与集合比较。"""

import re
import unicodedata

from novel2script.domain.continuity import CharacterSceneState, SceneStateSnapshot

_PUNCTUATION = re.compile(r"[\s\W_]+", re.UNICODE)
_LIST_SEPARATOR = re.compile(r"[、,，;；\n]+")
_BOILERPLATE = (
    "当前",
    "目前",
    "已经",
    "依然",
    "仍然",
    "仍处于",
    "处于",
    "保持",
)
_PHYSICAL_PREFIXES = ("身体状态", "身体", "伤势", "伤情", "身受", "身负")
_HEALTHY = {"完好", "健康", "正常", "无恙", "无伤", "毫发无伤"}
_BADLY_HURT = {"严重", "重伤", "重度受伤", "伤势严重", "伤情严重"}
_FIELD_PREFIXES = {
    "cultivation": ("修为", "境界"),
    "knowledge": ("已知", "得知", "知道", "了解到", "确认"),
    "possession": ("持有", "拥有", "随身携带"),
    "relationship": ("关系为",),
}


def normalize_key(value: str) -> str:
    """将人名等标识符归一化，不改变其语义。"""

    return _compact(value)


def semantically_equal(left: str, right: str, field: str = "") -> bool:
    """识别标点、空白和常见包装词差异，不做激进推断。"""

    first = _canonical(left, field)
    second = _canonical(right, field)
    if not first or not second:
        return first == second
    return first == second


def change_value_matches(
    declared: str,
    actual: str | list[str],
    field: str,
) -> bool:
    """核对变化声明；列表字段按成员包含判断，不要求完整快照全等。"""

    if isinstance(actual, str):
        return semantically_equal(declared, actual, field)
    declared_members = _members([declared], field)
    actual_members = _members(actual, field)
    return bool(declared_members) and declared_members <= actual_members


def state_map(states: list[CharacterSceneState]) -> dict[str, CharacterSceneState]:
    return {normalize_key(state.character): state for state in states}


def snapshot_has_state(snapshot: SceneStateSnapshot) -> bool:
    return bool(
        snapshot.characters
        or snapshot.time_label
        or snapshot.location
        or snapshot.established_facts
    )


def duplicate_character_names(states: list[CharacterSceneState]) -> list[str]:
    seen: dict[str, str] = {}
    duplicates: set[str] = set()
    for state in states:
        key = normalize_key(state.character)
        if key in seen:
            duplicates.add(seen[key])
        else:
            seen[key] = state.character
    return sorted(duplicates)


def _canonical(value: str, field: str) -> str:
    result = _compact(value)
    for word in _BOILERPLATE:
        result = result.replace(_compact(word), "")
    if field == "physical_condition":
        if result in {_compact(item) for item in _HEALTHY}:
            return "完好"
        if result in {_compact(item) for item in _BADLY_HURT}:
            return "重伤"
        for prefix in _PHYSICAL_PREFIXES:
            result = result.replace(_compact(prefix), "")
        if result in {"严重", "重度受伤"}:
            return "重伤"
    for prefix in _FIELD_PREFIXES.get(field, ()):
        normalized_prefix = _compact(prefix)
        if result.startswith(normalized_prefix):
            result = result.removeprefix(normalized_prefix)
            break
    return result


def _members(values: list[str], field: str) -> set[str]:
    members: set[str] = set()
    for value in values:
        for part in _LIST_SEPARATOR.split(value):
            canonical = _canonical(part, field)
            if canonical:
                members.add(canonical)
    return members


def _compact(value: str) -> str:
    normalized = unicodedata.normalize("NFKC", value).casefold()
    return _PUNCTUATION.sub("", normalized)
