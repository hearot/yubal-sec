"""Core domain models for the API."""

from datetime import UTC, datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field
from pydantic.json_schema import SkipJsonSchema
from yubal import AudioCodec, ContentKind, PhaseStats
from yubal.models.results import LibraryChanges

from yubal_api.domain.enums import JobSource, JobStatus
from yubal_api.services.library import LibraryImport


class ContentInfo(BaseModel):
    """Information about downloaded content (album, playlist, or track)."""

    title: str
    artist: str
    year: int | None = None
    track_count: int | None = None
    playlist_id: str = ""
    url: str | None = Field(default=None, json_schema_extra={"format": "uri"})
    thumbnail_url: str | None = Field(default=None, json_schema_extra={"format": "uri"})
    audio_codec: str | None = None  # e.g. "opus", "mp3"
    audio_bitrate: int | None = None  # kbps, e.g. 128
    kind: ContentKind = ContentKind.PLAYLIST


class Job(BaseModel):
    """A background sync job."""

    model_config = ConfigDict(validate_assignment=True)

    id: str
    url: str = Field(json_schema_extra={"format": "uri"})
    audio_format: AudioCodec = AudioCodec.OPUS
    max_items: int | None = None
    subscription_id: UUID | None = None
    source: JobSource = JobSource.MANUAL
    status: JobStatus = JobStatus.PENDING
    progress: float = 0.0
    content_info: ContentInfo | None = None
    download_stats: PhaseStats | None = None
    outcome: Literal["complete", "partial"] | None = None
    library_changes: LibraryChanges = Field(default_factory=LibraryChanges)
    library_import: LibraryImport | None = None
    playlist_preserved: bool = False
    retryable_tracks: int = 0
    retryable_ids: SkipJsonSchema[list[str]] = Field(default_factory=list, exclude=True)
    retry_ids: SkipJsonSchema[list[str] | None] = Field(default=None, exclude=True)
    smart_playlists: SkipJsonSchema[list[str] | None] = Field(
        default=None, exclude=True
    )
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    started_at: datetime | None = None
    completed_at: datetime | None = None
