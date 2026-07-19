"""场景卡重规划的确定性测试数据。"""

from typing import Any


def scene_card_replan_data() -> dict[str, Any]:
    scenes = []
    for ordinal in range(1, 41):
        sequence = 1 if ordinal <= 12 else 2 if ordinal <= 27 else 3
        scenes.append(
            {
                "scene_id": f"F01-S{ordinal:03d}",
                "sequence_number": sequence,
                "ordinal": ordinal,
                "heading": f"内景·线索地点{ordinal}·日",
                "target_minutes": 2.75,
                "characters": ["林舟"],
                "objective": "推动寻找父亲的行动",
                "conflict": "新的阻力迫使林舟选择",
                "turn": "林舟付出代价后得到下一条线索",
                "entry_state": "带着未解疑问",
                "exit_state": "获得进展但风险上升",
            }
        )
    return {
        "rationale": "把过度压缩的追查过程拆成具备阻力、选择和代价的有效场景。",
        "scenes": scenes,
    }
