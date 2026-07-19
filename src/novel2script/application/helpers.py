"""应用服务共享的批处理和上下文装配函数。"""

from collections.abc import Callable, Sequence

from pydantic import BaseModel

from novel2script.domain.adaptation import SceneCard, SeriesContinuityBible
from novel2script.domain.story import StoryBible

ProgressCallback = Callable[[str], None]


def no_progress(_: str) -> None:
    """默认空进度回调，保持应用层与终端框架解耦。"""


def batch_models(items: Sequence[BaseModel], max_chars: int) -> list[list[BaseModel]]:
    """按序列化字符数分批，并尽量保证归并批次至少包含两项。"""

    batches: list[list[BaseModel]] = []
    current: list[BaseModel] = []
    current_size = 0
    for item in items:
        size = len(item.model_dump_json(exclude_none=True))
        if current and current_size + size > max_chars and len(current) >= 2:
            batches.append(current)
            current = []
            current_size = 0
        current.append(item)
        current_size += size
    if current:
        batches.append(current)
    if len(batches) > 1 and len(batches[-1]) == 1:
        batches[-2].extend(batches.pop())
    return batches


def story_context_for_cards(
    bible: StoryBible,
    cards: Sequence[SceneCard],
) -> dict[str, object]:
    """只选择当前场景相关事实，避免每次发送完整故事圣经。"""

    names = {name for card in cards for name in card.characters}
    chunk_ids = {reference.chunk_id for card in cards for reference in card.source_refs}
    characters = [
        profile.model_dump(exclude_none=True)
        for profile in bible.characters
        if profile.name in names or names.intersection(profile.aliases)
    ]
    events = [
        event.model_dump(exclude_none=True)
        for event in bible.timeline
        if names.intersection(event.participants)
        or chunk_ids.intersection(ref.chunk_id for ref in event.source_refs)
    ]
    return {
        "premise": bible.premise,
        "themes": bible.themes,
        "world_rules": bible.world_rules,
        "characters": characters,
        "events": events,
        "must_keep": bible.must_keep,
    }


def continuity_context_for_film(
    continuity: SeriesContinuityBible | None,
    film_number: int,
) -> dict[str, object] | None:
    """提取本部开场状态和前一部交接状态。"""

    if continuity is None:
        return None
    current = next(
        (state for state in continuity.films if state.film_number == film_number),
        None,
    )
    previous = next(
        (state for state in continuity.films if state.film_number == film_number - 1),
        None,
    )
    return {
        "global_arc": continuity.global_arc,
        "immutable_series_facts": continuity.immutable_series_facts,
        "previous_film_ending": previous.model_dump() if previous else None,
        "current_film_state": current.model_dump() if current else None,
    }
