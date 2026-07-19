"""制片拆解表模型。"""

from pydantic import Field

from novel2script.domain.base import DomainModel


class SceneBreakdown(DomainModel):
    scene_number: int = Field(ge=1)
    scene_id: str
    heading: str
    location: str
    time_label: str = ""
    characters: list[str] = Field(default_factory=list)
    props: list[str] = Field(default_factory=list)
    source_chunks: list[str] = Field(default_factory=list)


class CharacterBreakdown(DomainModel):
    character: str
    scene_ids: list[str] = Field(default_factory=list)
    dialogue_chars: int = Field(ge=0)


class LocationBreakdown(DomainModel):
    location: str
    scene_ids: list[str] = Field(default_factory=list)


class PropBreakdown(DomainModel):
    prop: str
    scene_ids: list[str] = Field(default_factory=list)


class ProductionBreakdown(DomainModel):
    film_number: int = Field(ge=1)
    title: str
    scenes: list[SceneBreakdown] = Field(default_factory=list)
    characters: list[CharacterBreakdown] = Field(default_factory=list)
    locations: list[LocationBreakdown] = Field(default_factory=list)
    props: list[PropBreakdown] = Field(default_factory=list)
