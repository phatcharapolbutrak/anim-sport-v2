from dataclasses import dataclass, field
from typing import Optional
from enum import Enum


class SportType(str, Enum):
    FOOTBALL   = "football"
    BASKETBALL = "basketball"
    GOLF       = "golf"
    POKER      = "poker"
    OTHER      = "other"


class AgentStatus(str, Enum):
    PENDING = "pending"
    RUNNING = "running"
    SUCCESS = "success"
    FAILED  = "failed"
    SKIPPED = "skipped"


@dataclass
class RawInput:
    """Fetched article ready for the pipeline."""
    text: Optional[str] = None
    image_path: str = ""
    image_url: str = ""
    source: str = "rss"
    article_url: str = ""   # original article URL, used for duplicate detection


@dataclass
class NewsSummary:
    """Output from Summarizer Agent."""
    headline: str = ""
    what: str = ""
    where: str = ""
    when: str = ""
    why: str = ""
    caption: str = ""
    hashtags: str = "#AnimSport"
    sport_type: SportType = SportType.OTHER
    teams_or_players: list = field(default_factory=list)


@dataclass
class FactCheckResult:
    """Output from Fact Checker Agent."""
    passed: bool = True
    score: int = 100
    issues: list = field(default_factory=list)
    corrected_summary: Optional[NewsSummary] = None


@dataclass
class ImageResult:
    """Output from Image Gen Agent."""
    image_path: str = ""
    success: bool = False


@dataclass
class VideoResult:
    """Output from Video Agent."""
    video_path: str = ""
    status: AgentStatus = AgentStatus.PENDING
    error: str = ""

    @property
    def success(self) -> bool:
        return self.status == AgentStatus.SUCCESS


@dataclass
class PostResult:
    """Output from Social Poster Agent."""
    platform: str = ""
    post_id: str = ""
    success: bool = False
    error: str = ""


@dataclass
class PipelineResult:
    """Final result from Orchestrator — aggregates all agent outputs."""
    sport: str = ""
    summary: Optional[NewsSummary] = None
    fact_check: Optional[FactCheckResult] = None
    image: Optional[ImageResult] = None
    video: Optional[VideoResult] = None
    posts: list = field(default_factory=list)
    errors: list = field(default_factory=list)

    @property
    def success(self) -> bool:
        return len(self.errors) == 0 and bool(self.posts)
