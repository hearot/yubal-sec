"""Models for parsing ytmusicapi responses.

These are internal models used to parse and validate responses from
the YouTube Music API. They may change if the API changes.
"""

from typing import Any

from pydantic import (
    AliasChoices,
    BaseModel,
    ConfigDict,
    Field,
    ValidationError,
    field_validator,
)

__all__ = [
    "Album",
    "AlbumRef",
    "AlbumTrack",
    "Artist",
    "Playlist",
    "PlaylistTrack",
    "SearchResult",
    "Thumbnail",
]


class YTMusicModel(BaseModel):
    """Base model for ytmusicapi responses."""

    model_config = ConfigDict(extra="ignore", frozen=True)


class Thumbnail(YTMusicModel):
    """Video/album thumbnail."""

    url: str
    width: int
    height: int


class Artist(YTMusicModel):
    """Artist reference."""

    name: str
    id: str | None = None
    thumbnails: list[Thumbnail] = Field(default_factory=list)

    @field_validator("thumbnails", mode="before")
    @classmethod
    def _valid_portraits(cls, value: Any) -> list[Thumbnail]:
        portraits = []
        if isinstance(value, list):
            for entry in value:
                try:
                    portraits.append(Thumbnail.model_validate(entry))
                except ValidationError:
                    continue
        return portraits


class AlbumRef(YTMusicModel):
    """Album reference (in playlist/search results)."""

    id: str | None = None
    name: str


class TrackCredits(YTMusicModel):
    """Optional track-level data. Ignore malformed extras on a valid track."""

    is_explicit: bool | None = Field(default=None, alias="isExplicit")
    disc_number: int | None = Field(default=None, alias="discNumber")
    composers: list[str] = Field(
        default_factory=list, validation_alias=AliasChoices("composers", "composer")
    )
    producers: list[str] = Field(
        default_factory=list, validation_alias=AliasChoices("producers", "producer")
    )

    @field_validator("is_explicit", mode="before")
    @classmethod
    def _explicit_flag(cls, value: Any) -> bool | None:
        return value if isinstance(value, bool) else None

    @field_validator("disc_number", mode="before")
    @classmethod
    def _disc_number(cls, value: Any) -> int | None:
        text = str(value)
        if text.isdecimal() and len(text) <= 4 and int(text) > 0:
            return int(text)
        return None

    @field_validator("composers", "producers", mode="before")
    @classmethod
    def _credit_names(cls, value: Any) -> list[str]:
        names = []
        for credit in value if isinstance(value, list) else [value]:
            name = credit.get("name") if isinstance(credit, dict) else credit
            if isinstance(name, str) and name.strip():
                names.append(name.strip())
        return list(dict.fromkeys(names))


class PlaylistTrack(TrackCredits):
    """Track in a playlist."""

    video_id: str = Field(alias="videoId")
    video_type: str | None = Field(default=None, alias="videoType")
    title: str
    artists: list[Artist] = Field(default_factory=list)
    album: AlbumRef | None = None
    thumbnails: list[Thumbnail] = Field(default_factory=list)
    # Missing on some items (ytmusicapi only sets it when a duration is shown)
    duration_seconds: int | None = None


class Playlist(YTMusicModel):
    """Playlist response from get_playlist()."""

    title: str | None = None
    thumbnails: list[Thumbnail] = Field(default_factory=list)
    tracks: list[PlaylistTrack]
    unavailable_tracks_raw: list[dict[str, Any]] = Field(
        default_factory=list, alias="unavailable_tracks"
    )
    author: Artist | None = None  # Channel/creator name
    year: str | None = None

    @property
    def unavailable_count(self) -> int:
        """Number of unavailable tracks in the playlist."""
        return len(self.unavailable_tracks_raw)


class AlbumTrack(TrackCredits):
    """Track in an album.

    A track that is not available (greyed out on YouTube Music) comes without
    video ID and track number: it must not make the whole album unreadable.
    """

    video_id: str | None = Field(default=None, alias="videoId")
    title: str
    artists: list[Artist] = Field(default_factory=list)
    track_number: int | None = Field(default=None, alias="trackNumber")
    duration_seconds: int | None = None

    @field_validator("artists", mode="before")
    @classmethod
    def _artists_or_empty(cls, v: Any) -> Any:
        return [] if v is None else v


class Album(YTMusicModel):
    """Album response from get_album()."""

    title: str
    artists: list[Artist]
    year: str | None = None
    thumbnails: list[Thumbnail]
    tracks: list[AlbumTrack]
    album_type: str | None = Field(default=None, alias="type")

    @field_validator("album_type", mode="before")
    @classmethod
    def _album_type(cls, value: Any) -> str | None:
        known = {"album": "Album", "ep": "EP", "single": "Single"}
        return known.get(str(value).strip().casefold())


class SearchResult(YTMusicModel):
    """Song search result."""

    video_id: str = Field(alias="videoId")
    video_type: str | None = Field(default=None, alias="videoType")
    title: str
    artists: list[Artist] = Field(default_factory=list)
    album: AlbumRef | None = None
