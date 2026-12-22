"""Persistent scan requests as seen by independent API and scanner clients."""

from pathlib import Path

import pytest
from yubal_api.services.library import LibraryJournal, ScanItem, ScanReport


@pytest.mark.enable_socket
@pytest.mark.asyncio
@pytest.mark.parametrize("stage", ["extraction", "empty", "first_download"])
async def test_only_interrupted_library_writes_schedule_a_recovery_scan(
    tmp_path: Path, stage: str
) -> None:
    import asyncio
    from datetime import UTC, datetime
    from unittest.mock import patch

    from yt_dlp.utils import DownloadCancelled
    from yubal_api.services.job_event_bus import JobEventBus
    from yubal_api.services.job_executor import JobExecutor
    from yubal_api.services.job_store import JobStore

    journal = LibraryJournal(tmp_path / "journal")
    store = JobStore(
        clock=lambda: datetime.now(UTC),
        id_generator=lambda: "job",
        event_bus=JobEventBus(),
    )
    with (
        patch("ytmusicapi.YTMusic.get_playlist") as get_playlist,
        patch("ytmusicapi.YTMusic.get_song", return_value={}),
        patch("yt_dlp.YoutubeDL") as backend,
    ):
        if stage == "extraction":
            get_playlist.side_effect = ValueError("unavailable source")
        else:
            track = {
                "videoId": "video",
                "title": "Song",
                "videoType": "MUSIC_VIDEO_TYPE_OFFICIAL_SOURCE_MUSIC",
            }
            get_playlist.return_value = {
                "title": "Mix",
                "tracks": [] if stage == "empty" else [track],
            }
        # An interruption can precede the very first track completion event.
        backend.return_value.__enter__.return_value.download.side_effect = (
            DownloadCancelled("interrupted")
        )
        executor = JobExecutor(store, tmp_path / "music", library=journal)
        job = executor.create_and_start_job(
            "https://music.youtube.com/playlist?list=PLx"
        )
        assert job is not None
        async with asyncio.timeout(5):
            while not store.idle:
                await asyncio.sleep(0.01)
    assert job.status == "failed"
    journal.recover()
    batch = journal.pending()
    if stage == "first_download":
        assert batch.incremental and [item.id for item in batch.jobs] == ["job"]
    else:
        assert not batch.pending and batch.revision == 0


def test_acknowledgement_never_loses_newer_changes(tmp_path: Path) -> None:
    path = tmp_path / "changes.db"
    first = LibraryJournal(path)
    first.enqueue(ScanItem(id="a", directories=["A/Album", "Lists"]))
    snapshot = first.pending()
    assert snapshot.directories == ["A/Album", "Lists"]
    reopened = LibraryJournal(path)
    assert reopened.pending().revision == snapshot.revision
    reopened.report(ScanReport(revision=snapshot.revision, status="scanning"))
    reopened.enqueue(ScanItem(id="b", directories=["B"]))
    reopened.report(ScanReport(revision=snapshot.revision, status="scanned"))
    assert first.pending().directories == ["B"]
    with pytest.raises(ValueError):
        first.report(ScanReport(revision=1000, status="scanned"))
    assert first.pending().pending
    assert first.status().last_scan is not None


@pytest.mark.enable_socket
def test_worker_and_bot_cannot_exchange_permissions(tmp_path: Path) -> None:
    from datetime import UTC, datetime
    from types import SimpleNamespace

    from fastapi import Depends, FastAPI
    from fastapi.testclient import TestClient
    from sqlmodel import create_engine
    from yubal_api.api.routes import library
    from yubal_api.api.security import require_auth
    from yubal_api.services.auth_service import AuthService
    from yubal_api.services.job_event_bus import JobEventBus
    from yubal_api.services.job_store import JobStore
    from yubal_api.settings import Settings, get_settings

    app = FastAPI()
    app.include_router(
        library.router, prefix="/api", dependencies=[Depends(require_auth)]
    )
    app.state.auth = AuthService(
        create_engine("sqlite://"), scoped_keys={"w": "import", "b": "bot"}
    )
    key_path = tmp_path / "key"
    key_path.write_text("test" * 10)
    settings = Settings(
        root=tmp_path, library_import_enabled=True, import_key_file=key_path
    )
    app.dependency_overrides[get_settings] = lambda: settings
    app.state.services = SimpleNamespace(
        library=LibraryJournal(tmp_path / "journal"),
        job_store=JobStore(
            clock=lambda: datetime.now(UTC),
            id_generator=lambda: "a",
            event_bus=JobEventBus(),
        ),
    )
    with TestClient(app) as client:
        client.headers.update({"X-API-Key": "b"})
        assert client.get("/api/library/pending").status_code == 403
        assert client.post("/api/library/rescan").is_success
        assert client.get("/api/library/status").json()["pending"]
        assert client.get("/api/library/stats").json()["tracks"] == 0
        client.headers.update({"X-API-Key": "w"})
        assert client.post("/api/library/rescan").is_success
        assert client.get("/api/library/stats").status_code == 403
        batch = client.get("/api/library/pending").json()
        assert batch["incremental"] and batch["idle"]
        for state in ("scanning", "failed", "scanning", "scanned"):
            reply = client.post(
                "/api/library/report",
                json={"revision": batch["revision"], "status": state},
            )
            assert reply.is_success
            assert client.get("/api/library/pending").json()["pending"] == (
                state != "scanned"
            )


@pytest.mark.enable_socket
@pytest.mark.asyncio
async def test_partial_job_marks_playlist_changes_without_audio(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import asyncio
    from datetime import UTC, datetime

    from yubal.models.results import LibraryChanges, PlaylistDownloadResult
    from yubal.models.track import PlaylistInfo
    from yubal_api.services.job_event_bus import JobEventBus
    from yubal_api.services.job_executor import JobExecutor
    from yubal_api.services.job_store import JobStore
    from yubal_api.services.sync_service import SyncResult, SyncService

    files = PlaylistDownloadResult(
        playlist_info=PlaylistInfo(playlist_id="abc", title="Mix"),
        download_results=[],
        partial=True,
        retryable_ids=["xyz"],
        playlist_preserved=True,
        library_changes=LibraryChanges(lyrics=1),
        changed_directories=["A/B"],
    )
    journal = LibraryJournal(tmp_path / "journal")
    store = JobStore(
        clock=lambda: datetime.now(UTC),
        id_generator=lambda: "task",
        event_bus=JobEventBus(),
    )
    monkeypatch.setattr(
        SyncService, "run", lambda *_: SyncResult(success=True, files=files)
    )
    job = JobExecutor(store, tmp_path, library=journal).create_and_start_job(
        "https://music.youtube.com/playlist?list=abc"
    )
    assert job is not None
    async with asyncio.timeout(3):
        while not store.idle:
            await asyncio.sleep(0.01)
    assert job.status == "completed"
    assert (
        job.outcome == "partial"
        and job.playlist_preserved
        and job.retryable_tracks == 1
    )
    assert "retryable_ids" not in job.model_dump()
    assert job.library_import and job.library_import.status == "pending"
    assert journal.pending().directories == ["A/B"]
    store.clear_finished()
    assert journal.pending().pending


def test_recover_after_process_exit_and_retry(tmp_path: Path) -> None:
    journal = LibraryJournal(tmp_path / "journal")
    journal.begin("job")
    journal.recover()
    journal.recover()
    assert [job.id for job in journal.pending().jobs] == ["job"]
    assert journal.pending().incremental
    assert journal.status().last_scan is None


@pytest.mark.enable_socket
def test_shutdown_leaves_unrelated_files_alone(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from fastapi.testclient import TestClient
    from yubal_api.settings import get_settings

    monkeypatch.setenv("YUBAL_ROOT", str(tmp_path))
    monkeypatch.setenv("YUBAL_TEMP", str(tmp_path / "scratch"))
    monkeypatch.setenv("YUBAL_SCHEDULER_ENABLED", "false")
    get_settings.cache_clear()
    try:
        from yubal_api.api.app import create_app

        for folder in ("data", "scratch"):
            (tmp_path / folder).mkdir()
            (tmp_path / folder / "other.part").write_text("untouched")
        with TestClient(create_app()) as client:
            assert client.get("/api/sec").status_code == 200
        for folder in ("data", "scratch"):
            assert (tmp_path / folder / "other.part").is_file()
    finally:
        get_settings.cache_clear()


def test_pending_work_is_bounded_even_if_scanner_is_offline(tmp_path: Path) -> None:
    journal = LibraryJournal(tmp_path / "journal")
    for number in range(60):
        journal.enqueue(ScanItem(id=str(number), directories=["Albums"]))
    batch = journal.pending()
    assert len(batch.jobs) == 50
    for status in ("scanning", "scanned"):
        journal.report(ScanReport(revision=batch.revision, status=status))
    assert len(journal.pending().jobs) == 10
