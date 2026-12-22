"""A local outbox independent of the bounded, in-memory job history."""

import re
import sqlite3
from collections.abc import Iterator
from contextlib import closing, contextmanager
from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit

from pydantic import BaseModel, Field, field_validator


class LibraryImport(BaseModel):
    status: Literal["pending", "scanning", "failed", "scanned", "verified"]
    verified_tracks: int | None = Field(default=None, ge=0)
    url: str | None = None

    @field_validator("url")
    @classmethod
    def validate_url(cls, value: str | None) -> str | None:
        if value is not None:
            url = urlsplit(value)
            if (
                url.scheme not in {"https", "http"}
                or not url.hostname
                or url.username is not None
                or url.query
                or "\\" in value
                or any(c.isspace() for c in value)
                or not url.path.endswith("/app/")
                or not re.fullmatch(r"/playlist/[a-zA-Z0-9_-]+/show", url.fragment)
            ):
                raise ValueError("Expected a browser playlist URL without credentials")
        return value


class ScanItem(BaseModel):
    id: str
    directories: list[str] = Field(default_factory=list)
    playlist_name: str | None = None
    playlist_path: str | None = None
    paths: list[str] = Field(default_factory=list)


class ScanBatch(BaseModel):
    revision: int
    pending: bool
    idle: bool = True
    directories: list[str]
    incremental: bool
    jobs: list[ScanItem]
    status: str


class JobReport(LibraryImport):
    id: str
    status: Literal["scanned", "verified"]


class ScanReport(BaseModel):
    revision: int = Field(gt=0)
    status: Literal["scanning", "scanned", "failed"]
    jobs: list[JobReport] = Field(default_factory=list)


class LibraryStatus(BaseModel):
    enabled: bool
    pending: bool = False
    status: str = "disabled"
    revision: int = 0
    last_scan: int | None = None


class LibraryJournal:
    """Keep only unacknowledged writes, plus a monotonically increasing sequence."""

    def __init__(self, path: Path) -> None:
        self.path = path
        path.parent.mkdir(parents=True, exist_ok=True)
        with self._open() as db:
            db.execute(
                "CREATE TABLE IF NOT EXISTS changes("
                "revision INTEGER PRIMARY KEY AUTOINCREMENT, "
                "item TEXT NOT NULL, state TEXT DEFAULT 'pending')"
            )
            db.execute("CREATE TABLE IF NOT EXISTS active(id TEXT PRIMARY KEY)")
            db.execute(
                "CREATE TABLE IF NOT EXISTS history(id INTEGER PRIMARY KEY, ts INTEGER)"
            )

    def status(self) -> LibraryStatus:
        # Polling the dashboard should never deserialize entire playlists.
        with self._open() as db:
            seq = db.execute(
                "SELECT seq FROM sqlite_sequence WHERE name='changes'"
            ).fetchone()
            row = db.execute(
                "SELECT state FROM changes ORDER BY revision DESC LIMIT 1"
            ).fetchone()
            last = db.execute("SELECT ts FROM history WHERE id=1").fetchone()
        return LibraryStatus(
            enabled=True,
            revision=seq[0] if seq else 0,
            pending=bool(row),
            status=row[0] if row else ("scanned" if last else "idle"),
            last_scan=last[0] if last else None,
        )

    @contextmanager
    def _open(self) -> Iterator[sqlite3.Connection]:
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("BEGIN IMMEDIATE")
            yield db

    def recover(self) -> None:
        # A previous process may have exited after publishing audio but before
        # recording its destinations. A single incremental scan covers the gap.
        with self._open() as db:
            for (key,) in db.execute("SELECT id FROM active").fetchall():
                db.execute(
                    "INSERT INTO changes(item) VALUES (?)",
                    (ScanItem(id=key).model_dump_json(),),
                )
            db.execute("DELETE FROM active")

    def begin(self, job_id: str) -> None:
        with self._open() as db:
            db.execute("INSERT INTO active VALUES (?)", (job_id,))

    def finish(self, job_id: str, item: ScanItem | None) -> None:
        with self._open() as db:
            if item:
                db.execute(
                    "INSERT INTO changes(item) VALUES (?)", (item.model_dump_json(),)
                )
            db.execute("DELETE FROM active WHERE id=?", (job_id,))

    def enqueue(self, item: ScanItem) -> None:
        self.finish(item.id, item)

    def pending(self) -> ScanBatch:
        with self._open() as db:
            seq = db.execute(
                "SELECT seq FROM sqlite_sequence WHERE name='changes'"
            ).fetchone()
            rows = db.execute(
                "SELECT item,state,revision FROM changes ORDER BY revision LIMIT 50"
            ).fetchall()
        entries = [ScanItem.model_validate_json(item) for item, _, _ in rows]
        dirs = sorted({d for item in entries for d in item.directories})
        fallback = any(not item.directories for item in entries) or len(dirs) > 100
        return ScanBatch(
            revision=rows[-1][2] if rows else (seq[0] if seq else 0),
            pending=bool(rows),
            jobs=[item for item in entries if item.id],
            directories=[] if fallback else dirs,
            incremental=fallback,
            status=rows[-1][1] if rows else ("scanned" if seq else "idle"),
        )

    def report(self, report: ScanReport) -> dict[str, LibraryImport]:
        with self._open() as db:
            rows = db.execute(
                "SELECT revision,item,state FROM changes "
                "WHERE revision<=? ORDER BY revision LIMIT 51",
                (report.revision,),
            ).fetchall()
            if not rows or len(rows) > 50 or rows[-1][0] != report.revision:
                raise ValueError("Unknown or already acknowledged revision")
            items = [ScanItem.model_validate_json(row[1]) for row in rows]
            updates = {
                item.id: LibraryImport(status=report.status)
                for item in items
                if item.id
            }
            if report.status == "scanned":
                if rows[-1][2] != "scanning":
                    raise ValueError("Scan was not started")
                expected = {item.id: len(item.paths) for item in items}
                for job in report.jobs:
                    if job.id not in updates or (
                        job.status == "verified"
                        and (
                            not expected[job.id]
                            or expected[job.id] != job.verified_tracks
                        )
                    ):
                        raise ValueError("Invalid job verification")
                    updates[job.id] = LibraryImport(
                        status=job.status,
                        url=job.url if job.status == "verified" else None,
                        verified_tracks=job.verified_tracks,
                    )
                db.execute("INSERT OR REPLACE INTO history VALUES(1,unixepoch())")
                db.execute("DELETE FROM changes WHERE revision<=?", (report.revision,))
            else:
                db.execute(
                    "UPDATE changes SET state=? WHERE revision<=?",
                    (report.status, report.revision),
                )
            return updates
