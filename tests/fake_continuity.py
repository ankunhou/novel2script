"""多部电影连续性假数据。"""

from typing import Any


def continuity_data() -> dict[str, Any]:
    """返回两部电影的最小连续性圣经。"""

    return {
        "series_title": "归途系列",
        "global_arc": "林舟从追寻父亲到承担家族真相。",
        "immutable_series_facts": ["林舟在第一部结尾已经读过父亲的旧信"],
        "films": [
            {
                "film_number": 1,
                "opening_state": "林舟尚未离乡。",
                "ending_state": "林舟找到旧账本。",
                "characters": [
                    {
                        "character": "林舟",
                        "start_state": "逃避",
                        "end_state": "开始追查",
                        "knowledge_at_end": ["父亲主动失踪"],
                    }
                ],
                "unresolved_threads": ["旧账本的真相"],
                "handoff_to_next": "林舟带着账本回乡。",
            },
            {
                "film_number": 2,
                "opening_state": "林舟带着账本回乡。",
                "ending_state": "林舟公开真相。",
                "characters": [
                    {
                        "character": "林舟",
                        "start_state": "追查",
                        "end_state": "承担",
                        "knowledge_at_end": ["家族秘密的全貌"],
                    }
                ],
                "resolved_threads": ["旧账本的真相"],
            },
        ],
    }
