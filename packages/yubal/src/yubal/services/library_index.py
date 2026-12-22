"""Local, incremental catalogue. Never walk the music volume."""

import logging
import sqlite3
from collections.abc import Iterator
from contextlib import closing, contextmanager
from pathlib import Path
from stat import S_ISREG
from typing import NamedTuple

from rapidfuzz import fuzz

from yubal.models.track import TrackMetadata

logger = logging.getLogger(__name__)


class IndexedTrack(NamedTuple):
    path: Path
    unchanged: bool
    verified: bool
    cover: bool


class LibraryIndex:
    def __init__(self, path: Path, root: Path) -> None:
        self.path = path
        self.root = root

    @contextmanager
    def _open(self) -> Iterator[sqlite3.Connection]:
        self.path.parent.mkdir(exist_ok=True, parents=True)
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("""CREATE TABLE IF NOT EXISTS tracks(
              path TEXT PRIMARY KEY, video TEXT, codec TEXT,
              artist TEXT, album TEXT, title TEXT,
              lyrics INTEGER, cover INTEGER, missing INTEGER DEFAULT 0,
              size INTEGER, mtime_ns INTEGER, verified INTEGER,
              UNIQUE(video,codec))""")
            yield db

    def lookup(self, video: str, codec: str) -> IndexedTrack | None:
        """Only reuse an exact ID in the requested codec under this library."""
        try:
            with self._open() as db:
                row = db.execute(
                    "SELECT path,size,mtime_ns,verified,cover FROM tracks "
                    "WHERE video=? AND codec=?",
                    (video, codec),
                ).fetchone()
                if row:
                    path = self.root / row[0]
                    if (
                        path.resolve().is_relative_to(self.root.resolve())
                        and path.suffix == f".{codec}"
                        and not path.is_symlink()
                    ):
                        try:
                            info = path.stat()
                        except FileNotFoundError:
                            pass
                        else:
                            if S_ISREG(info.st_mode):
                                return IndexedTrack(
                                    path,
                                    (info.st_size, info.st_mtime_ns) == row[1:3],
                                    bool(row[3]),
                                    bool(row[4]),
                                )
                    db.execute("UPDATE tracks SET missing=1 WHERE path=?", (row[0],))
        except (sqlite3.Error, OSError, RuntimeError):
            logger.warning("Cannot inspect library index", exc_info=True)
        return None

    def record(
        self,
        track: TrackMetadata,
        path: Path,
        *,
        verified: bool,
        cover: bool,
        downloaded: bool = False,
    ) -> None:
        try:
            info = path.stat()
            relative = path.relative_to(self.root).as_posix()
            lyrics = (
                path.with_suffix(".lrc").is_file()
                or path.with_suffix(".yaml").is_file()
            )
            with self._open() as db:
                db.execute(
                    """INSERT OR REPLACE INTO tracks
                   (path,video,codec,artist,album,title,lyrics,cover,size,mtime_ns,verified)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
                    (
                        relative,
                        track.video_id if verified or downloaded else None,
                        path.suffix[1:],
                        track.primary_album_artist,
                        track.album,
                        track.title,
                        lyrics,
                        cover or (path.parent / "cover.jpg").is_file(),
                        info.st_size,
                        info.st_mtime_ns,
                        verified,
                    ),
                )
        except (sqlite3.Error, OSError, ValueError):
            logger.warning("Cannot update library index", exc_info=True)

    def stats(self) -> dict[str, int]:
        """Last observed state, including missing files detected on reuse."""
        with self._open() as db:
            row = db.execute("""
                SELECT count(*), count(DISTINCT artist || char(0) || album),
                count(DISTINCT artist), (SELECT count(*) FROM tracks WHERE missing),
                count(*) FILTER(WHERE NOT lyrics), count(*) FILTER(WHERE NOT cover)
                FROM tracks WHERE NOT missing""").fetchone()
        return dict(
            zip(
                (
                    "tracks",
                    "albums",
                    "artists",
                    "missing",
                    "without_lyrics",
                    "without_cover",
                ),
                row,
                strict=True,
            )
        )

    def suggestions(self, artist: str, title: str) -> list[dict[str, str]]:
        """Provide review candidates only. Never feed these to lookup()."""
        with self._open() as db:
            rows = db.execute(
                """SELECT artist,album,title FROM tracks
                WHERE artist=? COLLATE NOCASE AND NOT missing LIMIT 2000""",
                (artist,),
            )
            return [
                dict(artist=a, album=b, title=t)
                for a, b, t in rows
                if fuzz.ratio(t.casefold(), title.casefold()) >= 85
            ][:10]
