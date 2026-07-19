"""核心缓存迁移前的当前模型、语义和跨产物校验。"""

from copy import deepcopy
from pathlib import Path

from novel2script.application.analyze import load_source_chunks
from novel2script.application.approval import ApprovalService
from novel2script.application.planning import PlanningService
from novel2script.domain.adaptation import (
    AdaptationCandidateList,
    AdaptationPlan,
    ApprovedPlan,
    FilmOutline,
    SeriesContinuityBible,
)
from novel2script.domain.approval import ApprovalStage, StageApproval
from novel2script.domain.cache_migration import MigrationRepair
from novel2script.domain.quality import VoiceBible
from novel2script.domain.screenplay import FilmDraft
from novel2script.domain.story import StoryBible
from novel2script.errors import Novel2ScriptError
from novel2script.infrastructure.json_store import read_model
from novel2script.infrastructure.project import ProjectContext


def repair_draft_evidence(
    raw: dict[str, object],
    artifact: str,
) -> tuple[dict[str, object], list[MigrationRepair]]:
    """只把超出本场正文边界的旧 evidence_block 保守置空。"""

    repaired = deepcopy(raw)
    repairs: list[MigrationRepair] = []
    scenes = repaired.get("scenes")
    if not isinstance(scenes, list):
        return repaired, repairs
    for scene_index, scene in enumerate(scenes):
        if not isinstance(scene, dict):
            continue
        blocks = scene.get("blocks")
        continuity = scene.get("continuity")
        if not isinstance(blocks, list) or not isinstance(continuity, dict):
            continue
        changes = continuity.get("changes")
        if not isinstance(changes, list):
            continue
        for change_index, change in enumerate(changes):
            if not isinstance(change, dict):
                continue
            before = change.get("evidence_block")
            if type(before) is int and not 0 <= before < len(blocks):
                change["evidence_block"] = None
                repairs.append(
                    MigrationRepair(
                        artifact=artifact,
                        json_path=(
                            f"$.scenes[{scene_index}].continuity.changes"
                            f"[{change_index}].evidence_block"
                        ),
                        before=before,
                        after=None,
                        reason="旧证据索引超出本场 blocks 边界，无法可靠推断对应正文块。",
                    )
                )
    return repaired, repairs


def validate_core_chain(
    context: ProjectContext,
    bible: StoryBible,
    plan: AdaptationPlan,
    approved: ApprovedPlan,
    outlines: list[FilmOutline],
    continuity: SeriesContinuityBible | None,
    voice_bible: VoiceBible,
    drafts: list[FilmDraft],
) -> list[str]:
    """复用当前语义门并补足核心产物之间的不可猜测约束。"""

    _validate_plan(context, plan, approved)
    film_count = approved.candidate.film_count
    if len(outlines) != film_count or len(drafts) != film_count:
        raise Novel2ScriptError("大纲和汇总剧本数量必须与已批准电影数量一致。")
    known_refs = _known_chunk_references(context) | _story_reference_ids(bible)
    if not _bible_source_refs(bible).issubset(known_refs):
        raise Novel2ScriptError("故事圣经包含当前规范化原著分块之外的引用。")
    warnings: list[str] = []
    for number, outline in enumerate(outlines, start=1):
        _validate_outline(context, approved, outline, number, known_refs)
        warnings.extend(_budget_warnings(outline, number))
        _validate_approvals(context, outline, number)
    if film_count > 1:
        if continuity is None:
            raise Novel2ScriptError("多部电影项目缺少系列连续性圣经。")
        numbers = [state.film_number for state in continuity.films]
        if numbers != list(range(1, film_count + 1)):
            raise Novel2ScriptError("系列连续性圣经未按顺序完整覆盖全部电影。")
    warnings.extend(_validate_voice_bible(bible, voice_bible))
    for number, (outline, draft) in enumerate(zip(outlines, drafts, strict=True), start=1):
        warnings.extend(_validate_draft(outline, draft, number, known_refs))
    return warnings


def _validate_plan(
    context: ProjectContext,
    plan: AdaptationPlan,
    approved: ApprovedPlan,
) -> None:
    if plan.project_title != context.config.project.name:
        raise Novel2ScriptError("候选方案项目名与当前配置不一致。")
    generated = AdaptationCandidateList(
        recommended_candidate_id=plan.recommended_candidate_id,
        recommendation_reason=plan.recommendation_reason,
        candidates=plan.candidates,
    )
    PlanningService._validate_candidate_counts(
        generated,
        plan.requested_films,
        context.config.adaptation.max_films,
    )
    identifiers = [candidate.candidate_id for candidate in plan.candidates]
    expected = [f"candidate-{index:02d}" for index in range(1, len(identifiers) + 1)]
    if identifiers != expected or plan.recommended_candidate_id not in identifiers:
        raise Novel2ScriptError("候选方案 ID 或推荐方案引用不符合当前语义约束。")
    selected = next(
        (item for item in plan.candidates if item.candidate_id == approved.candidate.candidate_id),
        None,
    )
    if selected != approved.candidate:
        raise Novel2ScriptError("approved 快照与 candidates 中的同名候选不一致。")
    if approved.target_runtime_minutes != plan.target_runtime_minutes:
        raise Novel2ScriptError("approved 与 candidates 的目标片长不一致。")


def _validate_outline(
    context: ProjectContext,
    approved: ApprovedPlan,
    outline: FilmOutline,
    film_number: int,
    known_refs: set[str],
) -> None:
    treatment = outline.treatment
    if treatment.film_number != film_number:
        raise Novel2ScriptError(f"第 {film_number} 部 Treatment 的电影编号不一致。")
    if treatment.target_runtime_minutes != approved.target_runtime_minutes:
        raise Novel2ScriptError(f"第 {film_number} 部 Treatment 的目标片长不一致。")
    sequence_numbers = [item.sequence_number for item in treatment.sequences]
    if sequence_numbers != list(range(1, len(sequence_numbers) + 1)):
        raise Novel2ScriptError(f"第 {film_number} 部 Sequence 编号不连续。")
    expected_acts = {
        "three_act": {1, 2, 3},
        "five_act": {1, 2, 3, 4, 5},
    }.get(context.config.adaptation.structure)
    if expected_acts is not None and {item.act for item in treatment.sequences} != expected_acts:
        raise Novel2ScriptError(f"第 {film_number} 部 Treatment 未完整覆盖配置的幕结构。")
    treatment_refs = {ref.chunk_id for item in treatment.sequences for ref in item.source_refs}
    if not treatment_refs.issubset(known_refs):
        raise Novel2ScriptError(f"第 {film_number} 部 Treatment 包含越界原著引用。")
    expected_sequences = set(sequence_numbers)
    actual_sequences = {item.sequence_number for item in outline.scenes}
    if actual_sequences != expected_sequences:
        raise Novel2ScriptError(f"第 {film_number} 部场景卡未完整覆盖 Sequence。")
    ids = [item.scene_id for item in outline.scenes]
    ordinals = [item.ordinal for item in outline.scenes]
    expected_ids = [
        f"F{film_number:02d}-S{ordinal:03d}" for ordinal in range(1, len(outline.scenes) + 1)
    ]
    if ids != expected_ids or ordinals != list(range(1, len(outline.scenes) + 1)):
        raise Novel2ScriptError(f"第 {film_number} 部场景卡 ID 或顺序不连续。")
    card_refs = {ref.chunk_id for item in outline.scenes for ref in item.source_refs}
    if not card_refs.issubset(treatment_refs):
        raise Novel2ScriptError(f"第 {film_number} 部场景卡包含越界原著引用。")


def _validate_approvals(
    context: ProjectContext,
    outline: FilmOutline,
    film_number: int,
) -> None:
    for stage in ("treatment", "scene_cards"):
        typed_stage: ApprovalStage = stage
        path = context.paths.artifact("approvals", f"film-{film_number:02d}.{typed_stage}.json")
        approval = read_model(path, StageApproval)
        expected = ApprovalService._fingerprint(outline, typed_stage)
        if (
            approval.film_number != film_number
            or approval.stage != typed_stage
            or approval.artifact_fingerprint != expected
        ):
            raise Novel2ScriptError(
                f"第 {film_number} 部 {typed_stage} 人工批准与当前大纲指纹不一致。"
            )


def _validate_voice_bible(bible: StoryBible, voice_bible: VoiceBible) -> list[str]:
    names = {item.name for item in bible.characters}
    names.update(alias for item in bible.characters for alias in item.aliases)
    profiles = [item.character for item in voice_bible.profiles]
    if len(profiles) != len(set(profiles)):
        raise Novel2ScriptError("人物语言档案包含重复角色。")
    unknown = sorted(set(profiles) - names)
    if not unknown:
        return []
    return [f"人物语言档案含复合或非标准角色标识，原样保留：{unknown}"]


def _budget_warnings(outline: FilmOutline, film_number: int) -> list[str]:
    target = outline.treatment.target_runtime_minutes
    values = {
        "Treatment Sequence": sum(item.target_minutes for item in outline.treatment.sequences),
        "场景卡": sum(item.target_minutes for item in outline.scenes),
    }
    return [
        f"第 {film_number} 部 {label} 预算 {actual:.1f} 分钟偏离当前 90%～110% 生成门；原样保留。"
        for label, actual in values.items()
        if not target * 0.9 <= actual <= target * 1.1
    ]


def _bible_source_refs(bible: StoryBible) -> set[str]:
    return (
        {ref.chunk_id for item in bible.characters for ref in item.source_refs}
        | {ref.chunk_id for item in bible.locations for ref in item.source_refs}
        | {ref.chunk_id for item in bible.timeline for ref in item.source_refs}
        | {ref.chunk_id for item in bible.plot_threads for ref in item.source_refs}
    )


def _story_reference_ids(bible: StoryBible) -> set[str]:
    """兼容旧剧本把故事圣经实体稳定 ID 写入 chunk_id 的历史格式。"""

    return (
        {item.character_id for item in bible.characters if item.character_id}
        | {item.location_id for item in bible.locations if item.location_id}
        | {item.event_id for item in bible.timeline if item.event_id}
        | {item.thread_id for item in bible.plot_threads if item.thread_id}
    )


def _known_chunk_references(context: ProjectContext) -> set[str]:
    """接受旧版 packed chunk 全范围 ID 及其章级别别名。"""

    known: set[str] = set()
    for chunk in load_source_chunks(context):
        known.add(chunk.chunk_id)
        if chunk.chunk_id.startswith("PK"):
            prefix = chunk.chunk_id.split("-CH", maxsplit=1)[0]
            known.update(f"{prefix}-{chapter_id}" for chapter_id in chunk.chapter_ids)
    return known


def _validate_draft(
    outline: FilmOutline,
    draft: FilmDraft,
    film_number: int,
    known_refs: set[str],
) -> list[str]:
    if draft.film_number != film_number or draft.title != outline.treatment.title:
        raise Novel2ScriptError(f"第 {film_number} 部汇总剧本的编号或标题与大纲不一致。")
    expected_ids = [card.scene_id for card in outline.scenes]
    actual_ids = [scene.scene_id for scene in draft.scenes]
    if actual_ids != expected_ids:
        raise Novel2ScriptError(f"第 {film_number} 部汇总剧本未按大纲完整覆盖场景。")
    warnings: list[str] = []
    for card, scene in zip(outline.scenes, draft.scenes, strict=True):
        if scene.heading != card.heading:
            raise Novel2ScriptError(f"场景 {scene.scene_id} 的场景头与场景卡不一致。")
        scene_refs = {ref.chunk_id for ref in scene.source_refs}
        card_refs = {ref.chunk_id for ref in card.source_refs}
        if not scene_refs.issubset(known_refs):
            raise Novel2ScriptError(f"场景 {scene.scene_id} 包含故事圣经之外的原著引用。")
        if scene.source_refs != card.source_refs:
            warnings.append(
                f"场景 {scene.scene_id} 保留旧剧本的有效原著依据；与当前重规划场景卡不完全相同。"
            )
        for block in scene.blocks:
            refs = getattr(block, "source_refs", [])
            if any(ref.chunk_id not in known_refs for ref in refs):
                raise Novel2ScriptError(f"场景 {scene.scene_id} 的正文块包含未知原著引用。")
            if any(ref.chunk_id not in card_refs for ref in refs):
                warning = (
                    f"场景 {scene.scene_id} 的正文块保留旧剧本有效原著依据；"
                    "与当前重规划场景卡不完全相同。"
                )
                if warning not in warnings:
                    warnings.append(warning)
    return warnings


def relative_path(context: ProjectContext, path: Path) -> str:
    """统一写入审计的项目相对 POSIX 路径。"""

    return path.relative_to(context.paths.root).as_posix()
