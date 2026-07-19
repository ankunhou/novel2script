"""规划和大纲的跨字段业务不变量。"""

import asyncio

import pytest

from novel2script.application.analyze import AnalyzeService
from novel2script.application.ingest import IngestService
from novel2script.application.outline import OutlineService
from novel2script.application.planning import PlanningService
from novel2script.domain.adaptation import (
    AdaptationCandidateList,
    FilmTreatment,
    SceneCardList,
)
from novel2script.domain.story import SourceReference, StoryBible
from novel2script.errors import ModelOutputError, Novel2ScriptError
from novel2script.infrastructure.project import initialize_project
from novel2script.prompts.adaptation import treatment_prompt
from tests.fakes import FakeGenerator


def test_fixed_film_count_and_declared_count_cannot_be_silently_rewritten() -> None:
    generated = AdaptationCandidateList.model_validate(FakeGenerator._candidate_list())
    candidate = generated.candidates[0]
    candidate.films = candidate.films[:1]
    candidate.film_count = 1

    with pytest.raises(ModelOutputError, match="已固定改编为 2 部"):
        PlanningService._validate_candidate_counts(generated, 2, 3)

    candidate.film_count = 2
    with pytest.raises(ModelOutputError, match="声明 2 部"):
        PlanningService._validate_candidate_counts(generated, "auto", 3)


def test_configured_structure_is_present_in_treatment_prompt() -> None:
    generated = AdaptationCandidateList.model_validate(FakeGenerator._candidate_list())
    bible = StoryBible.model_validate(FakeGenerator._story_bible())

    prompt = treatment_prompt(
        bible,
        generated.candidates[0],
        1,
        110,
        structure="five_act",
    )

    assert "采用五幕式" in prompt
    assert "structure 配置为 five_act" in prompt


def test_plan_persists_effective_request_and_tracks_adaptation_config(tmp_path) -> None:
    context = initialize_project(tmp_path / "计划项目", "计划项目")
    source = tmp_path / "原著.txt"
    source.write_text("第一章 出发\n林舟离开故乡。", encoding="utf-8")
    generator = FakeGenerator()
    IngestService(context).run(source)
    asyncio.run(AnalyzeService(context, generator).run())
    plan = asyncio.run(PlanningService(context, generator).run(films=2, runtime=110))

    assert plan.requested_films == 2
    context.config.adaptation.structure = "five_act"
    with pytest.raises(Novel2ScriptError, match="候选方案不存在或已过期"):
        PlanningService(context).approve("candidate-01")


def test_fixed_film_count_requires_exactly_one_candidate() -> None:
    generated = AdaptationCandidateList.model_validate(FakeGenerator._candidate_list())
    generated.candidates.append(generated.candidates[0].model_copy(deep=True))

    with pytest.raises(ModelOutputError, match="必须只返回一个候选方案"):
        PlanningService._validate_candidate_counts(generated, 2, 3)


def test_auto_plan_rejects_candidates_above_configured_maximum() -> None:
    generated = AdaptationCandidateList.model_validate(FakeGenerator._candidate_list())
    candidate = generated.candidates[0]
    template = candidate.films[-1].model_copy(deep=True)
    for number in (3, 4):
        film = template.model_copy(deep=True)
        film.film_number = number
        candidate.films.append(film)
    candidate.film_count = 4

    with pytest.raises(ModelOutputError, match="超过配置上限 3 部"):
        PlanningService._validate_candidate_counts(generated, "auto", 3)


def test_outline_accepts_complete_covered_budgeted_cards() -> None:
    treatment, bible, cards = _valid_outline_inputs()

    OutlineService._validate_treatment(treatment, bible)
    OutlineService._normalize_scene_cards(cards, treatment.film_number)
    OutlineService._validate_scene_cards(cards, treatment)

    assert {item.sequence_number for item in cards.scenes} == {1, 2, 3}
    assert sum(item.target_minutes for item in cards.scenes) == 105


@pytest.mark.parametrize("failure", ["coverage", "budget", "reference", "identifier"])
def test_outline_rejects_semantically_invalid_scene_cards(failure: str) -> None:
    treatment, _, cards = _valid_outline_inputs()
    if failure == "coverage":
        cards.scenes = [item for item in cards.scenes if item.sequence_number != 2]
    elif failure == "budget":
        for item in cards.scenes:
            item.target_minutes = 1
    elif failure == "reference":
        cards.scenes[0].source_refs = [SourceReference(chunk_id="UNKNOWN", description="不存在")]
    OutlineService._normalize_scene_cards(cards, treatment.film_number)
    if failure == "identifier":
        cards.scenes[1].scene_id = cards.scenes[0].scene_id

    with pytest.raises(ModelOutputError):
        OutlineService._validate_scene_cards(cards, treatment)


def test_treatment_rejects_non_contiguous_sequences_and_unknown_source_refs() -> None:
    treatment, bible, _ = _valid_outline_inputs()
    treatment.sequences[1].sequence_number = 1
    with pytest.raises(ModelOutputError, match="连续且不重复"):
        OutlineService._validate_treatment(treatment, bible)

    treatment, bible, _ = _valid_outline_inputs()
    treatment.sequences[0].source_refs = [SourceReference(chunk_id="UNKNOWN", description="不存在")]
    with pytest.raises(ModelOutputError, match="不存在的原著分块"):
        OutlineService._validate_treatment(treatment, bible)


@pytest.mark.parametrize(
    ("structure", "expected"),
    [("three_act", "three_act"), ("five_act", "five_act")],
)
def test_treatment_must_cover_configured_act_structure(
    structure: str,
    expected: str,
) -> None:
    treatment, bible, _ = _valid_outline_inputs()
    if structure == "three_act":
        treatment.sequences[-1].act = 2

    with pytest.raises(ModelOutputError, match=expected):
        OutlineService._validate_treatment(treatment, bible, structure)

    OutlineService._validate_treatment(treatment, bible, "custom")


def _valid_outline_inputs() -> tuple[FilmTreatment, StoryBible, SceneCardList]:
    treatment = FilmTreatment.model_validate(FakeGenerator._treatment())
    bible = StoryBible.model_validate(FakeGenerator._story_bible())
    cards = SceneCardList.model_validate(FakeGenerator._scene_cards())
    return treatment, bible, cards
