"""电影拆分方案和分场大纲提示词。"""

import json
from typing import Literal

from novel2script.domain.adaptation import (
    AdaptationCandidate,
    ApprovedPlan,
    FilmOutline,
    FilmTreatment,
    SceneCardList,
)
from novel2script.domain.metrics import FilmLengthReport
from novel2script.domain.story import StoryBible


def plan_prompt(
    bible: StoryBible,
    films: int | str,
    max_films: int,
    runtime: int,
) -> str:
    """生成电影数量候选方案。"""

    count_instruction = (
        f"固定改编为 {films} 部电影，只生成一个候选方案。"
        if isinstance(films, int)
        else f"生成 1 部、2 部直到最多 {max_films} 部的有意义候选方案。"
    )
    return f"""
根据故事圣经设计院线电影改编方案。每部目标时长 {runtime} 分钟。
{count_instruction}

要求：
1. 不按字数或章节机械均分；每部必须有独立核心问题、高潮和阶段性结局。
2. 多部方案同时维护系列总弧，并说明跨电影钩子。
3. 明确必须压缩、合并或删除的内容及风险。
4. candidate_id 从 candidate-01 连续编号，films 数量必须等于 film_count。
5. score 综合戏剧完整度、压缩压力、商业可读性和原著忠实度。

<故事圣经>
{bible.model_dump_json(exclude_none=True)}
</故事圣经>
""".strip()


def treatment_prompt(
    bible: StoryBible,
    candidate: AdaptationCandidate,
    film_number: int,
    runtime: int,
    previous_treatments: list[FilmTreatment] | None = None,
    structure: Literal["three_act", "five_act", "custom"] = "three_act",
) -> str:
    """生成一部电影的 Treatment 与 Sequence 规划。"""

    pitch = candidate.films[film_number - 1]
    previous_payload = "\n".join(
        treatment.model_dump_json(exclude_none=True) for treatment in (previous_treatments or [])
    )
    structure_instruction = {
        "three_act": "采用三幕式组织全片，并用 Sequence 明确各幕转折。",
        "five_act": "采用五幕式组织全片，并明确五个递进阶段的转折与幕间升级。",
        "custom": "采用适合本片的自定义结构，并在 synopsis 中解释结构节点和转折。",
    }[structure]
    return f"""
为已批准方案中的第 {film_number} 部电影撰写完整 Treatment 和 Sequence 规划。
目标时长 {runtime} 分钟。{structure_instruction}

要求：
1. synopsis 应从开场写到结局，清楚呈现主要行动和因果，不写宣传文案。
2. 每个 Sequence 有独立目标、冲突和转折，时长总和接近目标时长。
3. 单部人物弧必须完整，同时准确衔接系列前后部。
4. source_refs 只能引用故事圣经已有引用；没有可靠依据时留空。
5. 必须承接前部电影的结尾状态，不得让人物知识、关系或关键道具无故重置。
6. structure 配置为 {structure}，不得静默改用其他结构。

<已批准方案>
{candidate.model_dump_json(exclude_none=True)}
</已批准方案>

<本部定位>
{pitch.model_dump_json(exclude_none=True)}
</本部定位>

<前部电影Treatment>
{previous_payload or "这是系列第一部，没有前部电影。"}
</前部电影Treatment>

<故事圣经>
{bible.model_dump_json(exclude_none=True)}
</故事圣经>
""".strip()


def continuity_prompt(
    approved: ApprovedPlan,
    treatments: list[FilmTreatment],
) -> str:
    """从全部 Treatment 建立跨电影状态账本。"""

    payload = "\n".join(item.model_dump_json(exclude_none=True) for item in treatments)
    return f"""
根据已批准系列方案和全部电影 Treatment，建立跨电影连续性圣经。

要求：
1. films 必须从 1 连续覆盖到 {approved.candidate.film_count}，不得遗漏。
2. 每部 ending_state 必须能直接衔接下一部 opening_state。
3. 跟踪主要人物的知识、关系、身体状态和关键物品，不得擅自增加情节。
4. 区分本部已解决与仍需后续回收的线索。
5. 最后一部 handoff_to_next 留空，之前各部说明交接点。

<已批准方案>
{approved.model_dump_json(exclude_none=True)}
</已批准方案>
<全部Treatment>
{payload}
</全部Treatment>
""".strip()


def scene_cards_prompt(treatment: FilmTreatment) -> str:
    """把 Treatment 细化为可逐场写作的场景卡。"""

    return f"""
把以下电影 Treatment 拆成完整、有序的场景卡。

要求：
1. 覆盖所有 Sequence；通常每场 0.5 到 3 分钟，避免无功能场景。
2. 每场必须改变信息、关系、处境或人物决定。
3. heading 使用中文电影剧本格式，例如“内景·出租屋·夜”。
4. ordinal 从 1 连续编号；scene_id 使用 F{treatment.film_number:02d}-S001 起连续编号。
5. 总 target_minutes 应接近 {treatment.target_runtime_minutes} 分钟。
6. 场景卡只写创作蓝图，不提前写完整对白。

<Treatment>
{treatment.model_dump_json(exclude_none=True)}
</Treatment>
""".strip()


def scene_card_replan_prompt(
    outline: FilmOutline,
    length: FilmLengthReport,
) -> str:
    """全片严重不足时重新规划场景卡，而不是机械拉长原场景。"""

    short_scenes = [
        scene.model_dump()
        for scene in length.scenes
        if scene.calculated_minutes < scene.target_minutes * 0.85
    ]
    return f"""
当前剧本正文只有 {length.calculated_minutes:.1f} 分钟，目标为 {length.target_minutes:.1f}
分钟，已严重不足。请在保持已批准 Treatment、人物因果和原著事实的前提下，重新规划
完整场景卡，不能只把原场景机械拉长。

要求：
1. 覆盖 Treatment 的全部 Sequence，总 target_minutes 为目标时长的 90%～110%。
2. 优先补足缺失的冲突升级、行动阻力、关系变化、选择代价和高潮准备/回收。
3. 新增场景必须承担明确戏剧功能，禁止重复信息、空洞闲聊、无因果支线和纯解释场。
4. 可以拆分负担过重的场景、合并重复场景，并重排 ordinal；不得改变 Treatment 结局。
5. source_refs 只能复用当前 Treatment 或场景卡已有依据；没有可靠依据时留空。
6. 返回 rationale，解释结构性调整如何解决篇幅不足。

<已批准Treatment>
{outline.treatment.model_dump_json(exclude_none=True)}
</已批准Treatment>
<当前场景卡>
{SceneCardList(scenes=outline.scenes).model_dump_json(exclude_none=True)}
</当前场景卡>
<明显过短场景指标>
{json.dumps(short_scenes, ensure_ascii=False)}
</明显过短场景指标>
""".strip()
