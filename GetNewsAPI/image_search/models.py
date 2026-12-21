from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from .reuse import UsageIndex


@dataclass
class ImageCandidate:
    provider: str
    asset_id: str = ""
    asset_key: str = ""
    image_url: str = ""
    download_url: str = ""
    thumbnail_url: str = ""
    source_page_url: str = ""
    canonical_source: str = ""
    creator_name: str = ""
    creator_url: str = ""
    license_name: str = ""
    license_version: str = ""
    license_url: str = ""
    attribution_text: str = ""
    width: int | None = None
    height: int | None = None
    orientation: str = ""
    mime_type: str = ""
    query: str = ""
    provider_rank: int = 0
    relevance_score: float = 0.0
    topic_score: float = 0.0
    quality_score: float = 0.0
    popularity_score: float = 0.0
    final_score: float = 0.0
    provider_threshold: float = 0.0
    url_hash: str = ""
    content_sha256: str = ""
    perceptual_hash: str = ""
    metadata: dict[str, Any] = field(default_factory=dict)
    identity_aliases: list[str] = field(default_factory=list)
    # Provider-supplied descriptions of the image, separate from ranking metadata.
    subject_text: str = ''
    # Photo-specific provider copy for public alt text.
    photo_description: str = ''

    def __post_init__(self) -> None:
        self.provider = (self.provider or "").strip().lower()
        try:
            self.width = int(self.width) if self.width is not None else None
        except (TypeError, ValueError):
            self.width = None
        try:
            self.height = int(self.height) if self.height is not None else None
        except (TypeError, ValueError):
            self.height = None
        if not self.download_url:
            self.download_url = self.image_url
        if not self.image_url:
            self.image_url = self.download_url
        if not self.asset_key:
            if self.asset_id:
                self.asset_key = f"{self.provider}:{self.asset_id}"
            else:
                seed = self.download_url or self.source_page_url or self.canonical_source
                self.asset_key = f"{self.provider}:url:{hashlib.sha256(seed.encode('utf-8')).hexdigest()}"
        if not self.url_hash:
            self.url_hash = hashlib.sha256((self.download_url or self.image_url).encode("utf-8")).hexdigest()
        if not self.orientation and self.width and self.height:
            if self.width > self.height:
                self.orientation = "landscape"
            elif self.width < self.height:
                self.orientation = "portrait"
            else:
                self.orientation = "square"

    @property
    def usable_url(self) -> str:
        return self.download_url or self.image_url


@dataclass
class DownloadedImage:
    content: bytes
    mime_type: str
    width: int
    height: int
    content_sha256: str
    perceptual_hash: str


@dataclass(frozen=True)
class RescueValidationResult:
    accepted: bool
    reason: str = ""


@dataclass
class StockRescueCandidate:
    candidate: ImageCandidate
    soft_reasons: tuple[str, ...] = ()
    hard_reason: str = ""
    downloaded: DownloadedImage | None = None
    group_index: int = 0
    thematic: bool = False


@dataclass
class StockRescueContext:
    entries: list[StockRescueCandidate] = field(default_factory=list)
    provider_precedence: tuple[str, ...] = ()
    downloader: Any = None
    license_policy: Any = None
    article_correlation_id: str = ""
    failed_transports: dict[tuple[str, str], str] = field(default_factory=dict)
    processed_transports: set[tuple[str, str]] = field(default_factory=set)
    candidate_attempts: int = 0
    download_attempts: int = 0
    attempted: bool = False
    completed: bool = False
    selected_provider: str = ""
    original_rejection_reason: str = ""
    candidates_available: int = 0
    # Only current usage blocks shared media. Any known delivery blocks a fresh upload.
    recent: UsageIndex | None = field(default=None, repr=False)
    published: UsageIndex | None = field(default=None, repr=False)
    candidate_groups: dict[int, int] = field(default_factory=dict)
    strict_attempted_transports: set[tuple[str, str]] = field(default_factory=set)
    article_context: dict[str, str] = field(default_factory=dict)
    # Keep aliases even for candidates excluded before the first download.
    observed: list[ImageCandidate] = field(default_factory=list, repr=False)
    # Keep incomplete checks across retries, even after their URLs leave the pool.
    incomplete: bool = False
    exhausted: bool = False


@dataclass
class ImageSearchResult:
    candidate: ImageCandidate | None = None
    downloaded: DownloadedImage | None = None
    providers_attempted: tuple[str, ...] = ()
    provider_failures: dict[str, str] = field(default_factory=dict)
    rejection_counts: dict[str, int] = field(default_factory=dict)
    all_available_providers_exhausted: bool = False
    search_budget_exhausted: bool = False
    provider_stats: dict[str, dict[str, Any]] = field(default_factory=dict)
    article_correlation_id: str = ""
    generation_allowed: bool = False
    rescue_context: StockRescueContext | None = None
    emergency_summary: dict[str, Any] = field(default_factory=dict)
