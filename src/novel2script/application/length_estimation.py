"""可复算的中文剧本时长和页数估算。"""

import math
import re
from collections import defaultdict
from datetime import UTC, datetime

from novel2script.domain.adaptation import FilmOutline, SceneCard
from novel2script.domain.metrics import (
    FilmLengthReport,
    LengthFinding,
    RuntimeEstimationProfile,
    SceneLengthMetric,
    SequenceLengthMetric,
)
from novel2script.domain.screenplay import (
    ActionBlock,
    DialogueBlock,
    FilmDraft,
    IntercutBlock,
    MontageBlock,
    NarrationBlock,
    SceneDraft,
    SpecialBlock,
    SuperBlock,
    TransitionBlock,
)


def calculate_length(
    draft: FilmDraft,
    outline: FilmOutline,
    profile: RuntimeEstimationProfile | None = None,
) -> FilmLengthReport:
    """用显式参数估算正文时长，不把模型自报分钟当作事实。"""

    selected = profile or RuntimeEstimationProfile()
    cards = {card.scene_id: card for card in outline.scenes}
    scenes = [_scene_metric(scene, cards[scene.scene_id], selected) for scene in draft.scenes]
    grouped: dict[int, list[SceneLengthMetric]] = defaultdict(list)
    for scene in scenes:
        grouped[scene.sequence_number].append(scene)
    sequence_targets = {
        sequence.sequence_number: float(sequence.target_minutes)
        for sequence in outline.treatment.sequences
    }
    sequences = [
        SequenceLengthMetric(
            sequence_number=number,
            scene_count=len(items),
            calculated_minutes=round(sum(item.calculated_minutes for item in items), 2),
            target_minutes=sequence_targets.get(
                number,
                max(0.1, sum(item.target_minutes for item in items)),
            ),
        )
        for number, items in sorted(grouped.items())
    ]
    target = float(outline.treatment.target_runtime_minutes)
    calculated = round(sum(item.calculated_minutes for item in scenes), 2)
    findings = _length_findings(draft, scenes, sequences, target, calculated)
    return FilmLengthReport(
        film_number=draft.film_number,
        title=draft.title,
        calculated_at=datetime.now(UTC),
        calculation_version=selected.calculation_version,
        estimation_profile=selected,
        target_minutes=target,
        model_estimated_minutes=round(sum(scene.estimated_minutes for scene in draft.scenes), 2),
        calculated_minutes=calculated,
        estimated_script_pages=round(sum(item.script_pages for item in scenes), 2),
        scenes=scenes,
        sequences=sequences,
        findings=findings,
    )


def _length_findings(
    draft: FilmDraft,
    scenes: list[SceneLengthMetric],
    sequences: list[SequenceLengthMetric],
    target: float,
    calculated: float,
) -> list[LengthFinding]:
    findings: list[LengthFinding] = []
    for scene in scenes:
        finding = _budget_finding(
            "scene", scene.scene_id, scene.calculated_minutes, scene.target_minutes
        )
        if finding:
            findings.append(finding)
    for sequence in sequences:
        finding = _budget_finding(
            "sequence",
            f"SEQ-{sequence.sequence_number:02d}",
            sequence.calculated_minutes,
            sequence.target_minutes,
        )
        if finding:
            findings.append(finding)
    film_finding = _budget_finding("film", f"FILM-{draft.film_number:02d}", calculated, target)
    if film_finding:
        findings.append(film_finding)
    return findings


def _scene_metric(
    scene: SceneDraft,
    card: SceneCard,
    profile: RuntimeEstimationProfile,
) -> SceneLengthMetric:
    dialogue_chars = action_chars = narration_chars = 0
    seconds = 0.0
    lines = 2
    for block in scene.blocks:
        if isinstance(block, DialogueBlock):
            chars = _chars(block.text)
            dialogue_chars += chars
            seconds += chars / profile.dialogue_chars_per_second
            seconds += profile.dialogue_pause_seconds
            lines += 2 + bool(block.parenthetical) + _wrapped_lines(block.text, 18)
        elif isinstance(block, NarrationBlock):
            chars = _chars(block.text)
            narration_chars += chars
            seconds += chars / profile.narration_chars_per_second
            seconds += profile.narration_pause_seconds
            lines += 2 + _wrapped_lines(block.text, 20)
        elif isinstance(block, ActionBlock):
            chars = _chars(block.text)
            action_chars += chars
            beats = len([item for item in re.split(r"[。！？；\n]+", block.text) if item.strip()])
            seconds += max(
                chars / profile.action_chars_per_second,
                beats * profile.action_beat_seconds,
            )
            lines += 1 + _wrapped_lines(block.text, 32)
        elif isinstance(block, (MontageBlock, IntercutBlock)):
            chars = sum(_chars(item) for item in block.beats)
            action_chars += chars
            seconds += chars / profile.montage_chars_per_second
            seconds += len(block.beats) * profile.montage_beat_seconds
            lines += 2 + sum(_wrapped_lines(item, 30) for item in block.beats)
        elif isinstance(block, (SuperBlock, SpecialBlock)):
            text = block.text
            action_chars += _chars(text)
            seconds += max(
                profile.minimum_visual_seconds,
                _chars(text) / profile.narration_chars_per_second,
            )
            lines += 2 + _wrapped_lines(text, 30)
        elif isinstance(block, TransitionBlock):
            seconds += profile.transition_seconds
            lines += 2
    return SceneLengthMetric(
        scene_id=scene.scene_id,
        sequence_number=card.sequence_number,
        dialogue_chars=dialogue_chars,
        action_chars=action_chars,
        narration_chars=narration_chars,
        formatted_lines=max(1, lines),
        script_pages=round(lines / profile.lines_per_page, 2),
        calculated_minutes=round(seconds / 60, 2),
        model_estimated_minutes=scene.estimated_minutes,
        target_minutes=card.target_minutes,
    )


def _budget_finding(
    scope: str, scope_id: str, actual: float, target: float
) -> LengthFinding | None:
    ratio = actual / target if target else 0.0
    deviation = abs(ratio - 1)
    if deviation < 0.3:
        return None
    severity = "error" if ratio < 0.5 or ratio > 1.5 else "warning"
    direction = "不足" if actual < target else "超出"
    return LengthFinding(
        code=f"{scope.upper()}_RUNTIME_{'SHORT' if actual < target else 'LONG'}",
        scope=scope,
        scope_id=scope_id,
        severity=severity,
        target_minutes=target,
        calculated_minutes=actual,
        message=f"{scope_id} 的正文确定性估算时长{direction}目标预算。",
    )


def _chars(text: str) -> int:
    return len(re.sub(r"\s+", "", text))


def _wrapped_lines(text: str, width: int) -> int:
    return max(1, math.ceil(_chars(text) / width))
