"""Read pending changes over HTTP and report the resulting library scan."""

import asyncio
import logging
import re
import time
from pathlib import PurePosixPath
from typing import Any

import httpx
from pydantic import BaseModel, Field, StrictBool

from yubal_api.services.library import ScanBatch, ScanItem

from .settings import Settings

logger = logging.getLogger(__name__)
SYNC_ERRORS = (ValueError, KeyError, TypeError, httpx.HTTPError, TimeoutError)


class ScanStatus(BaseModel):
    scanning: StrictBool
    last_scan: str | None = Field(default=None, alias="lastScan")
    error: str | None = None


class Worker:
    def __init__(self, settings: Settings, client: httpx.AsyncClient) -> None:
        self.settings = settings
        self.client = client
        self.yubal = settings.yubal_url.rstrip("/") + "/api"
        self.navidrome = settings.navidrome_url.rstrip("/") + "/rest"
        token, self.key = settings.keys()
        self.headers = {"Authorization": f"Bearer {token}"}
        self.revision: int | None = None
        self.ready_at = 0.0
        self._auth_rejected = False

    async def run(self) -> None:
        """Recover from the durable snapshot on startup, SSE wakes and a timer."""
        wake = asyncio.Event()
        retry = 5
        async with asyncio.TaskGroup() as group:
            listener = group.create_task(self.listen(wake))
            while True:
                wake.clear()
                try:
                    delay = await self.sync_once()
                except SYNC_ERRORS as exc:
                    if self._auth_rejected:
                        break
                    # The response body may include filenames or echoed credentials.
                    logger.warning(
                        "Library sync failed (%s), retrying in %ds",
                        type(exc).__name__,
                        retry,
                    )
                    await asyncio.sleep(retry)
                    retry = min(300, retry * 2)
                    continue
                # Optional verification can fail after a successful scan.
                if self._auth_rejected:
                    break
                retry = 5
                try:
                    await asyncio.wait_for(wake.wait(), timeout=delay)
                except TimeoutError:
                    continue
                # Coalesce bursts of job progress events.
                await asyncio.sleep(0.25)
            logger.error(
                "Navidrome rejected authentication. Check the player API key "
                "and restart the worker to resume scanning."
            )
            listener.cancel()
        # Exiting would let a service supervisor repeatedly submit the same key.
        await asyncio.Event().wait()

    async def listen(self, wake: asyncio.Event) -> None:
        retry = 5
        while True:
            try:
                async with self.client.stream(
                    "GET",
                    f"{self.yubal}/jobs/sse",
                    headers=self.headers,
                    timeout=httpx.Timeout(10, read=70),
                ) as stream:
                    stream.raise_for_status()
                    async for line in stream.aiter_lines():
                        if line.startswith("data:"):
                            retry = 5
                            wake.set()
            except httpx.HTTPError:
                logger.warning("Job stream unavailable, polling for changes")
            await asyncio.sleep(retry)
            retry = min(60, retry * 2)

    async def subsonic(
        self, endpoint: str, **params: str | list[str]
    ) -> dict[str, Any]:
        response = await self.client.post(
            f"{self.navidrome}/{endpoint}",
            data={
                "apiKey": self.key,
                "v": "1.16.1",
                "c": "yubal",
                "f": "json",
                **params,
            },
        )
        data = response.raise_for_status().json()["subsonic-response"]
        if data["status"] != "ok":
            error = data.get("error")
            if isinstance(error, dict) and error.get("code") in (40, 44):
                self._auth_rejected = True
            raise ValueError(f"{endpoint} failed")
        return data

    async def report(
        self, revision: int, status: str, jobs: list[dict[str, Any]] | None = None
    ) -> None:
        response = await self.client.post(
            f"{self.yubal}/library/report",
            headers=self.headers,
            json={"revision": revision, "status": status, "jobs": jobs or []},
        )
        response.raise_for_status()

    async def sync_once(self) -> float:
        """Check the durable snapshot and return seconds until the next check."""
        response = await self.client.get(
            f"{self.yubal}/library/pending", headers=self.headers
        )
        batch = ScanBatch.model_validate_json(response.raise_for_status().content)
        if not batch.pending or not batch.idle:
            self.revision = None
            return 60
        now = time.monotonic()
        if self.revision != batch.revision:
            self.revision = batch.revision
            self.ready_at = now + self.settings.navidrome_settle_seconds
        if self.ready_at > now:
            return self.ready_at - now
        try:
            return await self.scan(batch)
        except SYNC_ERRORS:
            await self.report(batch.revision, "failed")
            raise

    async def scan(self, batch: ScanBatch) -> float:
        folders = await self.subsonic("getMusicFolders")
        ids = [int(f["id"]) for f in folders["musicFolders"]["musicFolder"]]
        library = self.settings.navidrome_library_id
        if library is None and len(ids) == 1:
            library = ids[0]
        if library not in ids or not library or library < 0:
            raise ValueError("Select an accessible library with NAVIDROME_LIBRARY_ID")
        before = await self.scan_status()
        if before.scanning:
            return 5
        directories = dict.fromkeys(batch.directories)
        for job in batch.jobs:
            if path := job.playlist_path:
                directories[str(PurePosixPath(path).parent)] = None
        for directory in directories:
            if any(p in {"", ".", ".."} for p in directory.split("/")) or re.search(
                r"[:\\\x00-\x1f]", directory
            ):
                raise ValueError("Invalid relative library directory")
        targets = [f"{library}:{d}" for d in directories]
        if batch.incremental or not targets:
            targets = [f"{library}:"]
        async with asyncio.timeout(self.settings.navidrome_scan_timeout_seconds):
            started = await self.subsonic("startScan", target=targets)
            await self.report(batch.revision, "scanning")
            await self.wait_for_scan(
                before, ScanStatus.model_validate(started["scanStatus"])
            )
        # A player may be unable to list playlists. Once the scanner finished,
        # record that fact even if optional verification is unavailable.
        try:
            async with asyncio.timeout(60):
                jobs = await self.verify(batch.jobs)
        except SYNC_ERRORS:
            logger.warning("Scan finished, playlist verification unavailable")
            jobs = [{"id": job.id, "status": "scanned"} for job in batch.jobs]
        await self.report(batch.revision, "scanned", jobs)
        return 0

    async def verify(self, jobs: list[ScanItem]) -> list[dict[str, Any]]:
        """Only identify an imported M3U by exact title and ordered real paths."""
        results: list[dict[str, Any]] = [
            {"id": job.id, "status": "scanned"} for job in jobs
        ]
        root = self.settings.navidrome_music_root
        if not root:
            return results

        playlists = None
        for job, result in zip(jobs, results, strict=True):
            name, paths = job.playlist_name, job.paths
            if not job.playlist_path or not name or not paths:
                continue
            if playlists is None:
                listing = await self.subsonic("getPlaylists")
                playlists = listing["playlists"].get("playlist", [])
            matches = [p for p in playlists if p["name"] == name]
            if len(matches) != 1:
                continue
            playlist_id = matches[0]["id"]
            data = await self.subsonic("getPlaylist", id=playlist_id)
            playlist = data["playlist"]
            expected = [f"{root.rstrip('/')}/{path}" for path in paths]
            actual = [entry.get("path") for entry in playlist.get("entry", [])]
            if (
                playlist["id"] != playlist_id
                or playlist["name"] != name
                or playlist["songCount"] != len(paths)
                or actual != expected
            ):
                continue
            result.update(status="verified", verified_tracks=len(paths))
            base = self.settings.navidrome_public_url
            if base and re.fullmatch(r"[a-zA-Z0-9_-]+", playlist_id):
                result["url"] = f"{base.rstrip('/')}/app/#/playlist/{playlist_id}/show"
        return results

    async def scan_status(self) -> ScanStatus:
        data = await self.subsonic("getScanStatus")
        return ScanStatus.model_validate(data["scanStatus"])

    async def wait_for_scan(self, before: ScanStatus, started: ScanStatus) -> None:
        # startScan may return before the scanner starts, or after a fast scan.
        running = started.scanning
        while True:
            status = await self.scan_status()
            running |= status.scanning
            fresh = status.last_scan and status.last_scan != before.last_scan
            if not status.scanning and (running or fresh):
                if status.error:
                    raise ValueError("Navidrome reported a scan error")
                return
            await asyncio.sleep(2)
