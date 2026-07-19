"""不访问网络的结构化模型生成器。"""

from typing import Any

from pydantic import BaseModel

from novel2script.domain.adaptation import (
    AdaptationCandidateList,
    FilmTreatment,
    SceneCardList,
    SceneCardReplanResult,
    SeriesContinuityBible,
)
from novel2script.domain.quality import VoiceBibleResult
from novel2script.domain.screenplay import (
    ReviewResult,
    RevisedScene,
    SceneDraft,
)
from novel2script.domain.story import ChapterAnalysis, StoryBible
from tests.fake_continuity import continuity_data
from tests.fake_quality import voice_bible_data
from tests.fake_replan import scene_card_replan_data


class FakeGenerator:
    """按输出类型返回最小有效中文样例。"""

    def __init__(self) -> None:
        self.calls: list[str] = []
        self.prompts: list[str] = []

    async def generate[OutputT: BaseModel](
        self,
        output_type: type[OutputT],
        *,
        system: str,
        prompt: str,
        creative: bool = False,
    ) -> OutputT:
        self.calls.append(output_type.__name__)
        self.prompts.append(prompt)
        data = self._data_for(output_type)
        return output_type.model_validate(data)

    def _data_for(self, output_type: type[BaseModel]) -> dict[str, Any]:
        handlers = {
            ChapterAnalysis: self._chapter_analysis,
            StoryBible: self._story_bible,
            AdaptationCandidateList: self._candidate_list,
            FilmTreatment: self._treatment,
            SceneCardList: self._scene_cards,
            SceneCardReplanResult: scene_card_replan_data,
            SeriesContinuityBible: continuity_data,
            SceneDraft: self._scene_draft,
            ReviewResult: self._review,
            RevisedScene: self._revision,
            VoiceBibleResult: voice_bible_data,
        }
        return handlers[output_type]()

    @staticmethod
    def _chapter_analysis() -> dict[str, Any]:
        return {
            "chunk_id": "CH0001-P001",
            "chapter_id": "CH0001",
            "summary": "林舟离开故乡寻找失踪的父亲。",
            "dramatic_purpose": "建立人物目标。",
            "characters": [
                {
                    "name": "林舟",
                    "role": "主人公",
                    "traits": ["执着"],
                    "goals": ["寻找父亲"],
                    "facts": ["来自河湾镇"],
                }
            ],
            "locations": [],
            "events": [
                {
                    "title": "离乡",
                    "summary": "林舟踏上旅程。",
                    "participants": ["林舟"],
                    "importance": 5,
                }
            ],
            "plot_threads": [],
            "world_rules": [],
            "themes": ["成长"],
        }

    @staticmethod
    def _story_bible() -> dict[str, Any]:
        reference = {"chunk_id": "CH0001-P001", "description": "第一章明确记载"}
        return {
            "title": "试验小说",
            "premise": "青年寻找父亲并发现家族秘密。",
            "themes": ["成长", "亲情"],
            "tone": "现实冒险",
            "world_summary": "当代沿海小城。",
            "characters": [
                {
                    "name": "林舟",
                    "role": "主人公",
                    "traits": ["执着"],
                    "goals": ["寻找父亲"],
                    "arc": "从逃避到承担",
                    "source_refs": [reference],
                }
            ],
            "locations": [],
            "timeline": [
                {
                    "title": "离乡",
                    "summary": "林舟开始寻找父亲。",
                    "participants": ["林舟"],
                    "importance": 5,
                    "source_refs": [reference],
                }
            ],
            "plot_threads": [],
            "must_keep": ["林舟决定寻找父亲"],
            "adaptable": ["沿途枝节"],
        }

    @staticmethod
    def _candidate_list() -> dict[str, Any]:
        return {
            "recommended_candidate_id": "candidate-01",
            "recommendation_reason": "单部电影拥有最完整的主人公弧。",
            "candidates": [
                {
                    "candidate_id": "candidate-01",
                    "name": "单片版",
                    "film_count": 2,
                    "theme": "承担",
                    "strategy": "聚焦寻找父亲的主线。",
                    "score": 90,
                    "films": [
                        {
                            "film_number": 1,
                            "working_title": "归途",
                            "logline": "青年追寻失踪父亲。",
                            "central_question": "他能否面对真相？",
                            "protagonist_stage_arc": "从逃避到承担",
                            "opening": "林舟离乡。",
                            "climax": "林舟找到父亲留下的证据。",
                            "ending": "林舟回到故乡。",
                        },
                        {
                            "film_number": 2,
                            "working_title": "真相",
                            "logline": "青年带着证据返回故乡。",
                            "central_question": "他敢否公开真相？",
                            "protagonist_stage_arc": "从追查到承担",
                            "opening": "林舟回乡。",
                            "climax": "林舟公开证据。",
                            "ending": "故乡开始改变。",
                        },
                    ],
                }
            ],
        }

    @staticmethod
    def _treatment() -> dict[str, Any]:
        return {
            "film_number": 1,
            "title": "归途",
            "logline": "青年追寻失踪父亲。",
            "theme": "承担",
            "genre": "剧情冒险",
            "tone": "克制",
            "target_runtime_minutes": 110,
            "protagonist_goal": "找到父亲",
            "central_conflict": "真相威胁他的家庭认同",
            "opening_image": "清晨渡口",
            "inciting_incident": "收到父亲旧信",
            "midpoint": "发现父亲主动失踪",
            "climax": "公开家族秘密",
            "ending_image": "林舟重新渡河",
            "synopsis": "林舟收到旧信，离乡追查，最终公开真相并承担后果。",
            "sequences": [
                {
                    "sequence_number": 1,
                    "act": 1,
                    "title": "离乡",
                    "target_minutes": 30,
                    "objective": "建立目标",
                    "conflict": "家人反对",
                    "turn": "林舟登船",
                },
                {
                    "sequence_number": 2,
                    "act": 2,
                    "title": "追查",
                    "target_minutes": 40,
                    "objective": "寻找线索",
                    "conflict": "线索被隐藏",
                    "turn": "发现旧账本",
                },
                {
                    "sequence_number": 3,
                    "act": 3,
                    "title": "归来",
                    "target_minutes": 35,
                    "objective": "面对真相",
                    "conflict": "家族阻止公开",
                    "turn": "林舟公开证据",
                },
            ],
        }

    @staticmethod
    def _scene_cards() -> dict[str, Any]:
        specs = [(1, 15), (1, 15), (2, 13.5), (2, 13.5), (2, 13), (3, 12), (3, 12), (3, 11)]
        return {
            "scenes": [
                {
                    "scene_id": f"F01-S{ordinal:03d}",
                    "sequence_number": sequence,
                    "ordinal": ordinal,
                    "heading": (
                        "外景·河湾镇渡口·晨" if ordinal == 1 else f"外景·河湾镇·场景{ordinal}"
                    ),
                    "target_minutes": minutes,
                    "characters": ["林舟"],
                    "objective": f"推进第 {sequence} 段目标",
                    "conflict": "真相受到阻挡",
                    "turn": "林舟做出新选择",
                    "entry_state": "犹豫",
                    "exit_state": "更坚定",
                }
                for ordinal, (sequence, minutes) in enumerate(specs, start=1)
            ]
        }

    @staticmethod
    def _scene_draft() -> dict[str, Any]:
        return {
            "scene_id": "F01-S001",
            "heading": "外景·河湾镇渡口·晨",
            "summary": "林舟登上渡船。",
            "estimated_minutes": 2,
            "blocks": [
                {"kind": "action", "text": "晨雾压在河面。林舟攥紧旧信。"},
                {"kind": "dialogue", "character": "林舟", "text": "开船吧。"},
            ],
            "continuity": {
                "entry": {"characters": [{"character": "林舟", "alive": True}]},
                "exit": {"characters": [{"character": "林舟", "alive": True}]},
            },
        }

    @staticmethod
    def _review() -> dict[str, Any]:
        return {
            "overall_assessment": "结构清楚，但动作可以更具体。",
            "issues": [
                {
                    "severity": "warning",
                    "category": "character",
                    "scene_id": "F01-S001",
                    "description": "人物决定略显突然。",
                    "suggested_fix": "增加一次可见的犹豫和选择。",
                }
            ],
        }

    @staticmethod
    def _revision() -> dict[str, Any]:
        return {
            "scene": {
                "scene_id": "F01-S001",
                "heading": "外景·河湾镇渡口·晨",
                "summary": "林舟克服犹豫登上渡船。",
                "estimated_minutes": 2,
                "blocks": [
                    {"kind": "action", "text": "林舟退后一步，又展开父亲的旧信。"},
                    {"kind": "action", "text": "汽笛响起。他终于踏上跳板。"},
                    {"kind": "dialogue", "character": "林舟", "text": "开船吧。"},
                ],
                "continuity": {
                    "entry": {"characters": [{"character": "林舟", "alive": True}]},
                    "exit": {"characters": [{"character": "林舟", "alive": True}]},
                },
            },
            "resolved_issue_ids": ["ISS-F01-001"],
            "change_summary": "补充人物作出选择的可见过程。",
        }
