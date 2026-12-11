"""Persistent extraction cache backed by SQLite."""

from __future__ import annotations

import logging
import sqlite3
from pathlib import Path
from types import TracebackType

from yubal.models.enums import MatchResult
from yubal.models.track import TrackMetadata

logger = logging.getLogger(__name__)

CACHE_DB = "extraction_cache.db"


def _is_cacheable(metadata: TrackMetadata) -> bool:
    """Whether the metadata is the final word on its track.

    Not so for unmatched and unofficial tracks, and for the tracks whose album
    could not be read (a failed request, for instance): those are filed as
    matched, but have no album information, hence no track count. Caching
    them would keep the degraded metadata forever.
    """
    return (
        metadata.match_result == MatchResult.MATCHED
        and metadata.total_tracks is not None
    )


class ExtractionCache:
    """Persistent cache of previously extracted track metadata.

    Stores TrackMetadata by source_video_id in a SQLite database.
    Used to skip expensive YouTube Music API calls for already-processed tracks.

    Only confidently matched tracks are cached (MatchResult.MATCHED).
    Unmatched, unofficial, and error-fallback tracks are excluded so they
    can be re-attempted on subsequent syncs.

    Usage::

        cache = ExtractionCache(cache_dir)
        with cache:
            track = cache.get("video_id")
            cache.add(metadata)
    """

    def __init__(self, cache_dir: Path) -> None:
        self._path = cache_dir / CACHE_DB
        self._conn: sqlite3.Connection | None = None

    def load(self) -> None:
        """Open the database and ensure the schema exists."""
        if self._conn is not None:
            return
        # The cache only saves time: a database that cannot be opened (locked,
        # corrupt, read-only directory) must not make every download fail.
        try:
            self._path.parent.mkdir(parents=True, exist_ok=True)
            conn = sqlite3.connect(self._path)
        except (OSError, sqlite3.Error):
            logger.warning("Extraction cache unavailable", exc_info=True)
            return
        try:
            conn.execute(
                "CREATE TABLE IF NOT EXISTS cache ("
                "  video_id TEXT PRIMARY KEY,"
                "  metadata TEXT NOT NULL"
                ")"
            )
            conn.commit()
        except sqlite3.Error:
            logger.warning("Extraction cache unavailable", exc_info=True)
            conn.close()
            return
        self._conn = conn

    def get(self, video_id: str) -> TrackMetadata | None:
        """Look up cached metadata by source video ID."""
        if self._conn is None:
            return None
        try:
            row = self._conn.execute(
                "SELECT metadata FROM cache WHERE video_id = ?", (video_id,)
            ).fetchone()
        except sqlite3.Error:
            logger.warning("Failed to read the extraction cache", exc_info=True)
            return None
        if row is None:
            return None
        try:
            metadata = TrackMetadata.model_validate_json(row[0])
        except Exception:
            return None
        # Entries stored by versions that cached error fallbacks
        return metadata if _is_cacheable(metadata) else None

    def add(self, metadata: TrackMetadata) -> None:
        """Add a track to the cache if it's a confident match.

        Commits immediately so progress survives timeouts and crashes.
        Errors are logged and swallowed — losing a cache entry is better
        than crashing the sync.
        """
        if not _is_cacheable(metadata):
            return
        if self._conn is None:
            return
        try:
            self._conn.execute(
                "INSERT OR REPLACE INTO cache (video_id, metadata) VALUES (?, ?)",
                (metadata.source_video_id, metadata.model_dump_json()),
            )
            self._conn.commit()
        except sqlite3.Error:
            logger.warning(
                "Failed to cache metadata for '%s'", metadata.title, exc_info=True
            )

    def close(self) -> None:
        """Close the database connection."""
        if self._conn is not None:
            self._conn.close()
            self._conn = None

    def __enter__(self) -> ExtractionCache:
        self.load()
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc_val: BaseException | None,
        exc_tb: TracebackType | None,
    ) -> None:
        self.close()

    def __len__(self) -> int:
        if self._conn is None:
            return 0
        row = self._conn.execute("SELECT COUNT(*) FROM cache").fetchone()
        return row[0] if row else 0
