"""故事提取和故事圣经模型。"""

from pydantic import Field

from novel2script.domain.base import DomainModel


class SourceReference(DomainModel):
    """一条事实在原著分块中的依据。"""

    chunk_id: str
    description: str


class ExtractedCharacter(DomainModel):
    """分块阶段提取的人物信息。"""

    name: str
    aliases: list[str] = Field(default_factory=list)
    role: str
    traits: list[str] = Field(default_factory=list)
    goals: list[str] = Field(default_factory=list)
    facts: list[str] = Field(default_factory=list)


class ExtractedLocation(DomainModel):
    """分块阶段提取的地点。"""

    name: str
    description: str
    dramatic_function: str = ""


class ExtractedEvent(DomainModel):
    """按原著顺序记录的关键事件。"""

    title: str
    summary: str
    participants: list[str] = Field(default_factory=list)
    causes: list[str] = Field(default_factory=list)
    consequences: list[str] = Field(default_factory=list)
    importance: int = Field(ge=1, le=5)


class ExtractedPlotThread(DomainModel):
    """伏笔、谜团或持续冲突。"""

    name: str
    setup: str
    development: str = ""
    payoff: str = ""
    status: str


class ChapterAnalysis(DomainModel):
    """单个原著分块的结构化分析。"""

    chunk_id: str
    chapter_id: str
    summary: str
    dramatic_purpose: str
    characters: list[ExtractedCharacter] = Field(default_factory=list)
    locations: list[ExtractedLocation] = Field(default_factory=list)
    events: list[ExtractedEvent] = Field(default_factory=list)
    plot_threads: list[ExtractedPlotThread] = Field(default_factory=list)
    world_rules: list[str] = Field(default_factory=list)
    themes: list[str] = Field(default_factory=list)


class CharacterProfile(DomainModel):
    """全局去重后的人物档案。"""

    character_id: str = ""
    name: str
    aliases: list[str] = Field(default_factory=list)
    role: str
    traits: list[str] = Field(default_factory=list)
    goals: list[str] = Field(default_factory=list)
    arc: str = ""
    immutable_facts: list[str] = Field(default_factory=list)
    source_refs: list[SourceReference] = Field(default_factory=list)


class LocationProfile(DomainModel):
    """全局地点档案。"""

    location_id: str = ""
    name: str
    description: str
    dramatic_function: str = ""
    source_refs: list[SourceReference] = Field(default_factory=list)


class StoryEvent(DomainModel):
    """全局故事时间线上的关键事件。"""

    event_id: str = ""
    title: str
    summary: str
    participants: list[str] = Field(default_factory=list)
    causes: list[str] = Field(default_factory=list)
    consequences: list[str] = Field(default_factory=list)
    importance: int = Field(ge=1, le=5)
    source_refs: list[SourceReference] = Field(default_factory=list)


class PlotThread(DomainModel):
    """全局伏笔和冲突线。"""

    thread_id: str = ""
    name: str
    setup: str
    development: str = ""
    payoff: str = ""
    status: str
    source_refs: list[SourceReference] = Field(default_factory=list)


class StoryBible(DomainModel):
    """电影改编的权威原著事实摘要。"""

    title: str
    premise: str
    themes: list[str] = Field(default_factory=list)
    tone: str
    world_summary: str
    world_rules: list[str] = Field(default_factory=list)
    characters: list[CharacterProfile] = Field(default_factory=list)
    locations: list[LocationProfile] = Field(default_factory=list)
    timeline: list[StoryEvent] = Field(default_factory=list)
    plot_threads: list[PlotThread] = Field(default_factory=list)
    must_keep: list[str] = Field(default_factory=list)
    adaptable: list[str] = Field(default_factory=list)
