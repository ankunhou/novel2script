"""与框架无关的领域模型。"""

from novel2script.domain.adaptation import AdaptationPlan, FilmOutline
from novel2script.domain.screenplay import FilmDraft, ReviewReport
from novel2script.domain.source import SourceManifest
from novel2script.domain.story import StoryBible

__all__ = [
    "AdaptationPlan",
    "FilmDraft",
    "FilmOutline",
    "ReviewReport",
    "SourceManifest",
    "StoryBible",
]
