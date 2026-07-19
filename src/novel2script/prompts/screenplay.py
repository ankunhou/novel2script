"""逐场写作、审查和定点修订提示词。"""

import json
import math

from novel2script.domain.adaptation import FilmOutline, SceneCard
from novel2script.domain.screenplay import ReviewIssue, SceneDraft

DRAFT_PROMPT_VERSION = "draft-v4-budget-density"
REVISION_PROMPT_VERSION = "revision-v3-length-aware"


def draft_scene_prompt(
    outline: FilmOutline,
    card: SceneCard,
    story_context: dict[str, object],
    previous_summary: str,
    next_card: SceneCard | None,
) -> str:
    """为单场装配最小但充分的上下文。"""

    next_context = next_card.model_dump_json() if next_card else "本场是本部最后一场"
    minimum_chars = max(120, round(card.target_minutes * 260))
    recommended_chars = max(minimum_chars, round(card.target_minutes * 360))
    minimum_beats = max(3, math.ceil(card.target_minutes * 6))
    maximum_beats = max(minimum_beats, math.ceil(card.target_minutes * 10))
    return f"""
根据场景卡写一场可拍摄的中文电影剧本。

要求：
1. 场景目标、冲突、转折和出场状态必须与场景卡一致。
2. 用可见、可听的行动表达，避免小说式心理说明和镜头调度堆砌。
3. 对白符合人物身份，有潜台词，避免借人物之口解释观众已经知道的信息。
4. 按专业剧本语义选择动作、对白、旁白、画外音/离屏对白、双人对白、蒙太奇、
   交叉剪辑、字幕、特殊段落和转场；不要用动作段落冒充这些类型。
5. continuity 必须记录人物、修为、伤势、道具、知识、关系、时间和地点的进场状态、
   出场状态及本场变化；changes 与正文中的可见证据一致。
6. source_refs 只能复用场景卡提供的原著依据，不得虚构；关键动作段落也要携带依据。
7. 正文中的可拍行动和有效对白必须真正支撑场景卡预算，不能只把 estimated_minutes
   填成目标值。本场预算 {card.target_minutes:.1f} 分钟，正文有效中文字符建议约
   {minimum_chars}～{recommended_chars} 字，并包含约 {minimum_beats}～{maximum_beats}
   个推动冲突、关系或选择的有效节拍。不足时深化阻力、行动反应、关系变化和代价，
   禁止用环境堆字、重复解释或闲聊注水。
8. estimated_minutes 接近场景卡预算；summary 用于下一场连续性衔接。
9. scene_id 和 heading 必须原样保留。

<电影定位>
{outline.treatment.model_dump_json(exclude={"synopsis", "sequences"})}
</电影定位>

<当前场景卡>
{card.model_dump_json()}
</当前场景卡>

<相关故事事实>
{json.dumps(story_context, ensure_ascii=False)}
</相关故事事实>

<上一场摘要>{previous_summary or "这是开场"}</上一场摘要>
<下一场场景卡>{next_context}</下一场场景卡>
""".strip()


def review_prompt(
    outline: FilmOutline,
    scenes: list[SceneDraft],
    story_context: dict[str, object],
) -> str:
    """审查一批连续场景并返回可执行问题。"""

    payload = "\n".join(scene.model_dump_json() for scene in scenes)
    return f"""
审查以下连续电影场景。只报告有明确证据、能执行修复的问题。

重点检查：
1. 人物知识、关系、伤势、道具、地点和时间连续性。
2. 是否与原著核心事实或已批准大纲冲突。
3. 人物行为是否符合既定目标和弧光。
4. 节奏、重复信息、无效对白和剧本格式。
5. scene_id 必须指向实际存在的场景；issue_id 暂时可留空。

<Treatment>
{outline.treatment.model_dump_json(exclude={"synopsis"})}
</Treatment>
<相关故事事实>
{json.dumps(story_context, ensure_ascii=False)}
</相关故事事实>
<待审查场景>
{payload}
</待审查场景>
""".strip()


def revision_prompt(
    scene: SceneDraft,
    issues: list[ReviewIssue],
    card: SceneCard,
) -> str:
    """只修订指定场景，不扩散修改。"""

    issue_payload = "\n".join(issue.model_dump_json() for issue in issues)
    pacing_instruction = ""
    if any(issue.category == "pacing" for issue in issues):
        pacing_instruction = """
篇幅问题必须按场景预算进行实质性收敛：过短时补充主动对抗、动作节拍、关系变化、
选择与代价及有潜台词的有效对白；过长时删除重复信息和不改变局势的段落。禁止用环境
描写堆字、重复解释、无因果闲聊或脱离原著的新支线充数。estimated_minutes 不能代替
正文扩写，修订结果会用确定性算法重新计算。
""".strip()
    return f"""
根据审查问题定点修订场景。输入的原场景就是当前最新版本；保留没有问题的有效内容，
不改 scene_id 和 heading。修订后仍须满足原场景卡目标，保持 source_refs 可追溯，
同步更新 continuity 进出场状态和变化。resolved_issue_ids 只列出实际处理的问题。
{pacing_instruction}

<场景卡>{card.model_dump_json()}</场景卡>
<原场景>{scene.model_dump_json()}</原场景>
<审查问题>{issue_payload}</审查问题>
""".strip()
