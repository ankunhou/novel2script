"""金标准场景的低温质量评审提示词。"""

from novel2script.domain.evaluation import GoldenSceneCase
from novel2script.domain.screenplay import SceneDraft


def scene_quality_judge_prompt(case: GoldenSceneCase, scene: SceneDraft) -> str:
    """要求模型只依据原文、场景卡和正文给出三项可解释评分。"""

    return f"""
你是电影剧本质量评测员。只依据输入证据评分，不补写、不改写剧本。

评分维度（0～100）：
1. fidelity_score：是否保留原文核心事实，且没有虚构会改变因果的新事实。
2. continuity_score：人物知识、行动动机、进出场状态和场景转折是否自洽。
3. dialogue_score：人物对白是否自然、有潜台词、能区分人物并推动行动；没有对白时，
   根据场景卡是否确实无需对白评分，不能机械给零分。

evidence 必须引用可核对的短证据；violations 只列明确问题。不要根据文风偏好扣分。

<原文片段>{case.source_excerpt}</原文片段>
<批准场景卡>{case.card.model_dump_json()}</批准场景卡>
<上一场摘要>{case.previous_summary or "这是开场"}</上一场摘要>
<待评剧本>{scene.model_dump_json()}</待评剧本>
""".strip()
