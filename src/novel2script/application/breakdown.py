"""从结构化剧本生成场景、角色、地点和道具表。"""

import csv
import os
import re
from collections import defaultdict
from pathlib import Path

from novel2script.application.artifacts import load_current_draft
from novel2script.domain.breakdown import (
    CharacterBreakdown,
    LocationBreakdown,
    ProductionBreakdown,
    PropBreakdown,
    SceneBreakdown,
)
from novel2script.domain.screenplay import DialogueBlock, SceneDraft
from novel2script.infrastructure.json_store import unique_temporary_path, write_model
from novel2script.infrastructure.project import ProjectContext


class BreakdownService:
    """生成编剧核对和制片预估可直接使用的拆解表。"""

    def __init__(self, context: ProjectContext) -> None:
        self.context = context

    def run(self, film_number: int) -> ProductionBreakdown:
        draft, _, _ = load_current_draft(self.context, film_number)
        scenes = [_scene_row(scene, index) for index, scene in enumerate(draft.scenes, start=1)]
        character_scenes: dict[str, list[str]] = defaultdict(list)
        dialogue_chars: dict[str, int] = defaultdict(int)
        location_scenes: dict[str, list[str]] = defaultdict(list)
        prop_scenes: dict[str, list[str]] = defaultdict(list)
        for scene, row in zip(draft.scenes, scenes, strict=True):
            for character in row.characters:
                character_scenes[character].append(row.scene_id)
            for block in scene.blocks:
                if isinstance(block, DialogueBlock):
                    dialogue_chars[block.character] += len(re.sub(r"\s+", "", block.text))
            location_scenes[row.location].append(row.scene_id)
            for prop in row.props:
                prop_scenes[prop].append(row.scene_id)
        report = ProductionBreakdown(
            film_number=film_number,
            title=draft.title,
            scenes=scenes,
            characters=[
                CharacterBreakdown(
                    character=name,
                    scene_ids=ids,
                    dialogue_chars=dialogue_chars[name],
                )
                for name, ids in sorted(character_scenes.items())
            ],
            locations=[
                LocationBreakdown(location=name, scene_ids=ids)
                for name, ids in sorted(location_scenes.items())
            ],
            props=[
                PropBreakdown(prop=name, scene_ids=ids) for name, ids in sorted(prop_scenes.items())
            ],
        )
        write_model(
            self.context.paths.artifact("reports", f"film-{film_number:02d}.breakdown.json"),
            report,
        )
        self._write_tables(report)
        return report

    def _write_tables(self, report: ProductionBreakdown) -> None:
        folder = self.context.paths.output / "reports" / f"film-{report.film_number:02d}"
        folder.mkdir(parents=True, exist_ok=True)
        _write_csv(
            folder / "场景表.csv",
            ["场号", "场景ID", "场景标题", "地点", "时间", "人物", "道具", "原著分块"],
            [
                [
                    item.scene_number,
                    item.scene_id,
                    item.heading,
                    item.location,
                    item.time_label,
                    "、".join(item.characters),
                    "、".join(item.props),
                    "、".join(item.source_chunks),
                ]
                for item in report.scenes
            ],
        )
        _write_csv(
            folder / "角色出场表.csv",
            ["角色", "出场数", "场景", "对白字符"],
            [
                [
                    item.character,
                    len(item.scene_ids),
                    "、".join(item.scene_ids),
                    item.dialogue_chars,
                ]
                for item in report.characters
            ],
        )
        _write_csv(
            folder / "场景地点表.csv",
            ["地点", "场景数", "场景"],
            [
                [item.location, len(item.scene_ids), "、".join(item.scene_ids)]
                for item in report.locations
            ],
        )
        _write_csv(
            folder / "道具表.csv",
            ["道具", "场景数", "场景"],
            [[item.prop, len(item.scene_ids), "、".join(item.scene_ids)] for item in report.props],
        )


def _scene_row(scene: SceneDraft, number: int) -> SceneBreakdown:
    entry = scene.continuity.entry
    exit_state = scene.continuity.exit
    characters = {state.character for state in [*entry.characters, *exit_state.characters]}
    characters.update(block.character for block in scene.blocks if isinstance(block, DialogueBlock))
    props = {
        prop for state in [*entry.characters, *exit_state.characters] for prop in state.possessions
    }
    for change in scene.continuity.changes:
        if change.field == "possession":
            props.update(filter(None, [change.before, change.after]))
    location, heading_time = _parse_heading(scene.heading)
    return SceneBreakdown(
        scene_number=number,
        scene_id=scene.scene_id,
        heading=scene.heading,
        location=entry.location or location,
        time_label=entry.time_label or heading_time,
        characters=sorted(characters),
        props=sorted(props),
        source_chunks=sorted({reference.chunk_id for reference in scene.source_refs}),
    )


def _parse_heading(heading: str) -> tuple[str, str]:
    parts = [part.strip() for part in re.split(r"[·•]", heading) if part.strip()]
    if len(parts) >= 3:
        return "·".join(parts[1:-1]), parts[-1]
    match = re.match(r"(?:INT\.?|EXT\.?|内景|外景)\s*(.+?)(?:\s*[-—]\s*(.+))?$", heading, re.I)
    if match:
        return match.group(1).strip(), (match.group(2) or "").strip()
    return heading, ""


def _write_csv(path: Path, header: list[str], rows: list[list[object]]) -> None:
    temporary = unique_temporary_path(path)
    try:
        with temporary.open("w", encoding="utf-8-sig", newline="") as stream:
            writer = csv.writer(stream)
            writer.writerow(header)
            writer.writerows(rows)
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)
