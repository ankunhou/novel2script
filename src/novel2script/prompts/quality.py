"""人物语言档案和专项精修提示词。"""

from novel2script.domain.adaptation import FilmOutline
from novel2script.domain.quality import QualityPassMode, VoiceBible
from novel2script.domain.screenplay import SceneDraft
from novel2script.domain.story import StoryBible


def voice_bible_prompt(bible: StoryBible, outlines: list[FilmOutline]) -> str:
    """建立能直接约束对白写作的人物语言档案。"""

    arcs = [outline.treatment.character_arcs for outline in outlines]
    return f"""
根据故事圣经和电影人物弧光，为主要人物建立中文对白语言档案。
档案必须能区分人物：说明语速与句式、常用词域、避免词、潜台词策略、情绪泄露方式，
以及面对不同关系对象时的语言变化。不要写空泛形容词，不要虚构原著事实。

<故事圣经>{bible.model_dump_json()}</故事圣经>
<电影人物弧光>{arcs}</电影人物弧光>
""".strip()


def quality_pass_prompt(
    mode: QualityPassMode,
    scenes: list[SceneDraft],
    voice_bible: VoiceBible | None,
) -> str:
    """按单一目标检查，避免一次审查职责过宽。"""

    focus = {
        "dialogue": "只检查人物声音区分、潜台词、说明性对白、重复和可删对白。category 使用 dialogue。",
        "actionability": "只检查无法看见或听见的心理描写、抽象动作、过度镜头指令和不可执行动作。category 使用 actionability。",
        "rhythm": "只检查场内节拍、进出场时机、重复节拍、过早或过迟转折。category 使用 pacing。",
    }[mode]
    voice = voice_bible.model_dump_json() if voice_bible else "尚未建立人物语言档案"
    payload = "\n".join(scene.model_dump_json() for scene in scenes)
    return f"""
对以下连续场景执行专项精修检查。{focus}
只报告有正文证据、能定点修复的问题；scene_id 必须来自输入，issue_id 留空。

<人物语言档案>{voice}</人物语言档案>
<场景>{payload}</场景>
""".strip()
