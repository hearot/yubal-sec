"""Contract tests at the two HTTP boundaries of yubal-navidrome."""

import asyncio
import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from urllib.parse import parse_qs

import httpx
import pytest
from yubal_api.navidrome import Settings, Worker

# asyncio uses a socket pair for the event loop. HTTP stays in MockTransport.
pytestmark = [pytest.mark.asyncio, pytest.mark.enable_socket]

YUBAL_KEY = "test-yubal-key-only-for-this-fixture"
NAVIDROME_KEY = "test-player-key"


class Servers:
    def __init__(self) -> None:
        self.pending: dict[str, Any] = {
            "revision": 7,
            "status": "pending",
            "pending": True,
            "idle": True,
            "incremental": False,
            "directories": ["Artist/A & B", "_Playlists", "Artist/A & B"],
            "jobs": [
                {"id": "job1", "playlist_path": None, "paths": []},
            ],
        }
        self.reports: list[dict[str, Any]] = []
        self.scans: list[list[str]] = []
        self.folders = [{"id": 42, "name": "Music"}]
        self.states = [{"scanning": False, "lastScan": "before"}]
        self.started: dict[str, Any] = {"scanning": True}
        self.finished: dict[str, Any] = {"scanning": False, "lastScan": "after"}
        self.error: str | None = None
        self.error_code = 0
        self.playlists = [{"id": "p1", "name": "Mix", "songCount": 3}]
        self.entries = [
            {"path": "/music/A/1.opus"},
            {"path": "/music/A/2.opus"},
            {"path": "/music/A/1.opus"},
        ]

    def __call__(self, request: httpx.Request) -> httpx.Response:
        assert not request.url.query
        if request.url.host == "yubal.test":
            assert request.headers["Authorization"] == f"Bearer {YUBAL_KEY}"
            assert NAVIDROME_KEY.encode() not in request.content
            if request.url.path == "/api/library/pending":
                return httpx.Response(200, json=self.pending)
            assert request.url.path == "/api/library/report"
            self.reports.append(json.loads(request.content))
            return httpx.Response(204)

        assert request.url.host == "navidrome.test"
        assert "Authorization" not in request.headers
        assert request.method == "POST"
        assert request.headers["content-type"] == "application/x-www-form-urlencoded"
        form = parse_qs(request.content.decode())
        assert form["apiKey"] == [NAVIDROME_KEY]
        assert form["f"] == ["json"]
        assert "fullScan" not in form
        assert YUBAL_KEY.encode() not in request.content
        data: dict[str, Any] = {"status": "ok"}
        match request.url.path:
            case "/music/rest/getMusicFolders":
                data["musicFolders"] = {"musicFolder": self.folders}
            case "/music/rest/getScanStatus":
                data["scanStatus"] = self.states.pop(0)
            case "/music/rest/startScan":
                self.scans.append(form["target"])
                data["scanStatus"] = self.started
                self.states.append(self.finished)
            case "/music/rest/getPlaylists":
                data["playlists"] = {"playlist": self.playlists}
            case "/music/rest/getPlaylist":
                assert form["id"] == ["p1"]
                data["playlist"] = {**self.playlists[0], "entry": self.entries}
            case _:
                pytest.fail(f"unexpected endpoint {request.url.path}")
        if self.error and request.url.path.endswith(self.error):
            data.update(
                status="failed",
                error={"code": self.error_code, "message": NAVIDROME_KEY},
            )
        return httpx.Response(200, json={"subsonic-response": data})


@pytest.fixture
def servers() -> Servers:
    return Servers()


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    yubal = tmp_path / "import-key"
    yubal.write_text(YUBAL_KEY + "\n")
    navidrome = tmp_path / "api-key"
    navidrome.write_text(NAVIDROME_KEY + "\n")
    return Settings(
        yubal_url="https://yubal.test",
        yubal_import_key_file=yubal,
        navidrome_url="https://navidrome.test/music/",
        navidrome_api_key_file=navidrome,
        navidrome_settle_seconds=0,
    )


async def test_one_selective_scan_for_a_batch(
    settings: Settings, servers: Servers
) -> None:
    async with httpx.AsyncClient(transport=httpx.MockTransport(servers)) as client:
        await Worker(settings, client).sync_once()
    assert servers.scans == [["42:Artist/A & B", "42:_Playlists"]]
    assert servers.reports == [
        {"revision": 7, "status": "scanning", "jobs": []},
        {
            "revision": 7,
            "status": "scanned",
            "jobs": [{"id": "job1", "status": "scanned"}],
        },
    ]
    assert not servers.states


async def test_settle_after_queue_drains_and_each_new_revision(
    settings: Settings, servers: Servers, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Keep asyncio's clock running while we advance the worker's clock.
    now = 34.1
    monkeypatch.setattr(
        "yubal_api.navidrome.worker.time", SimpleNamespace(monotonic=lambda: now)
    )
    settings.navidrome_settle_seconds = 30
    async with httpx.AsyncClient(transport=httpx.MockTransport(servers)) as client:
        worker = Worker(settings, client)
        servers.pending["pending"] = False
        await worker.sync_once()
        servers.pending.update(pending=True, idle=False)
        await worker.sync_once()
        servers.pending["idle"] = True
        assert await worker.sync_once() == pytest.approx(30)
        now += 20
        assert await worker.sync_once() == pytest.approx(10)
        servers.pending["revision"] += 1
        assert await worker.sync_once() == pytest.approx(30)
        now += 29
        assert await worker.sync_once() == pytest.approx(1)
        assert servers.scans == []
        assert servers.reports == []
        now += 1
        assert await worker.sync_once() == 0
        assert len(servers.scans) == 1
        assert servers.reports[-1]["revision"] == 8


async def test_busy_scanner_rechecks_idle_queue_before_starting(
    settings: Settings, servers: Servers
) -> None:
    servers.states.insert(0, {"scanning": True})
    async with httpx.AsyncClient(transport=httpx.MockTransport(servers)) as client:
        worker = Worker(settings, client)
        assert await worker.sync_once() > 0
        servers.pending.update(idle=False)
        await worker.sync_once()
        assert servers.scans == []
        servers.pending.update(idle=True, revision=8)
        await worker.sync_once()
    assert len(servers.scans) == 1
    assert servers.reports[-1]["revision"] == 8


@pytest.mark.parametrize("directory", ["../other", "/music", "D:\\Music", "bad\nname"])
async def test_never_sends_paths_outside_the_library(
    settings: Settings, servers: Servers, directory: str
) -> None:
    servers.pending["directories"] = [directory]
    async with httpx.AsyncClient(transport=httpx.MockTransport(servers)) as client:
        with pytest.raises(ValueError):
            await Worker(settings, client).sync_once()
    assert not servers.scans
    assert servers.reports[-1]["status"] == "failed"


async def test_multiple_libraries_need_explicit_visible_id(
    settings: Settings, servers: Servers
) -> None:
    servers.folders.append({"id": 6, "name": "Second"})
    async with httpx.AsyncClient(transport=httpx.MockTransport(servers)) as client:
        for choice in (None, 99):
            settings.navidrome_library_id = choice
            with pytest.raises(ValueError, match="library"):
                await Worker(settings, client).sync_once()
            assert servers.scans == []
            assert servers.reports[-1]["status"] == "failed"
        settings.navidrome_library_id = 6
        servers.pending.update(incremental=True)
        await Worker(settings, client).sync_once()
        assert servers.scans == [["6:"]]


@pytest.mark.parametrize("endpoint", ["startScan", "getScanStatus", "getMusicFolders"])
async def test_subsonic_error_on_http_200_does_not_acknowledge_changes(
    settings: Settings, servers: Servers, endpoint: str
) -> None:
    servers.error = endpoint
    async with httpx.AsyncClient(transport=httpx.MockTransport(servers)) as client:
        with pytest.raises(ValueError) as err:
            await Worker(settings, client).sync_once()
    assert NAVIDROME_KEY not in str(err.value)
    assert servers.reports == [{"revision": 7, "status": "failed", "jobs": []}]


@pytest.mark.parametrize("code", [40, 44])
@pytest.mark.parametrize("endpoint", ["startScan", "getPlaylists"])
async def test_rejected_credentials_pause_until_restart(
    settings: Settings,
    servers: Servers,
    code: int,
    endpoint: str,
    caplog: pytest.LogCaptureFixture,
) -> None:
    settings.navidrome_music_root = "/music"
    servers.pending["jobs"][0].update(
        playlist_name="Mix", playlist_path="Lists/Mix.m3u", paths=["A/1.opus"]
    )
    servers.error, servers.error_code = endpoint, code
    listening, stopped = asyncio.Event(), asyncio.Event()

    async def transport(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/jobs/sse"):
            listening.set()
            try:
                await asyncio.Event().wait()
            finally:
                stopped.set()
        await listening.wait()
        return servers(request)

    async with httpx.AsyncClient(transport=httpx.MockTransport(transport)) as client:
        task = asyncio.create_task(Worker(settings, client).run())
        try:
            await asyncio.wait_for(stopped.wait(), timeout=1)
            await asyncio.sleep(0)
            assert not task.done()
            assert len(servers.scans) == 1
            if endpoint == "startScan":
                assert servers.reports == [
                    {"revision": 7, "status": "failed", "jobs": []}
                ]
            else:
                assert [r["status"] for r in servers.reports] == ["scanning", "scanned"]
                assert servers.reports[-1]["jobs"] == [
                    {"id": "job1", "status": "scanned"}
                ]
            assert "restart" in caplog.text
            assert NAVIDROME_KEY not in caplog.text
            assert YUBAL_KEY not in caplog.text
        finally:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)


@pytest.mark.parametrize("reason", ["stale", "errored", "busy"])
async def test_requires_fresh_completed_scan(
    settings: Settings, servers: Servers, reason: str
) -> None:
    if reason == "stale":
        servers.started = servers.finished = servers.states[0]
    elif reason == "errored":
        servers.finished.update(error="unable to read library")
    else:
        servers.finished.update(scanning=True)
    settings.navidrome_scan_timeout_seconds = 0.02
    async with httpx.AsyncClient(transport=httpx.MockTransport(servers)) as client:
        with pytest.raises((TimeoutError, ValueError)):
            await Worker(settings, client).sync_once()
    assert [r["status"] for r in servers.reports] == ["scanning", "failed"]


@pytest.mark.parametrize(
    "case",
    ["exact", "reordered", "simulated", "count", "root", "duplicate", "absent"],
)
async def test_verifies_only_an_unambiguous_playlist_with_exact_real_paths(
    settings: Settings, servers: Servers, case: str
) -> None:
    settings.navidrome_music_root = "/music"
    settings.navidrome_public_url = "https://player.test/base"
    servers.pending["directories"] = ["A"]
    servers.pending["jobs"][0].update(
        playlist_name="Mix",
        playlist_path="Lists/Mix [abcdefgh].m3u",
        paths=["A/1.opus", "A/2.opus", "A/1.opus"],
    )
    match case:
        case "reordered":
            servers.entries.sort(key=lambda e: e["path"])
        case "simulated":
            for entry in servers.entries:
                entry["path"] = entry["path"].removeprefix("/music/")
        case "count":
            servers.playlists[0]["songCount"] = 4
        case "root":
            settings.navidrome_music_root = "/other"
        case "duplicate":
            servers.playlists.append({"id": "p2", "name": "Mix", "songCount": 3})
        case "absent":
            servers.playlists.clear()
    async with httpx.AsyncClient(transport=httpx.MockTransport(servers)) as client:
        await Worker(settings, client).sync_once()
    assert servers.scans == [["42:A", "42:Lists"]]
    job = servers.reports[-1]["jobs"][0]
    if case == "exact":
        assert job == {
            "id": "job1",
            "status": "verified",
            "verified_tracks": 3,
            "url": "https://player.test/base/app/#/playlist/p1/show",
        }
    else:
        assert job == {"id": "job1", "status": "scanned"}


@pytest.mark.parametrize(
    "values",
    [
        {"navidrome_url": "https://admin:secret@navidrome.test/"},
        {"yubal_url": "https://yubal.test/?key=secret"},
        {"navidrome_public_url": "javascript:alert(1)"},
        {"navidrome_public_url": "https://player.test/#untrusted"},
        {"navidrome_music_root": "relative"},
    ],
)
async def test_rejects_unsafe_base_urls_and_relative_roots(
    settings: Settings, values: dict[str, str]
) -> None:
    with pytest.raises(ValueError) as err:
        Settings.model_validate({**settings.model_dump(), **values})
    assert "secret" not in str(err.value)


@pytest.mark.parametrize("key", ["", YUBAL_KEY, "key1\nkey2"])
async def test_needs_separate_single_credentials(
    settings: Settings, servers: Servers, key: str
) -> None:
    settings.navidrome_api_key_file.write_text(key)
    async with httpx.AsyncClient(transport=httpx.MockTransport(servers)) as client:
        with pytest.raises(ValueError):
            Worker(settings, client)


async def test_job_events_wake_snapshot_check_even_with_empty_event_payload(
    settings: Settings, servers: Servers
) -> None:
    servers.pending["pending"] = False
    done = asyncio.Event()
    initial = asyncio.Event()

    async def transport(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/jobs/sse":
            assert request.headers["Authorization"] == f"Bearer {YUBAL_KEY}"
            await initial.wait()
            servers.pending["pending"] = True
            return httpx.Response(200, text=": heartbeat\n\ndata: {}\n\n")
        response = servers(request)
        if request.url.path == "/api/library/pending":
            initial.set()
        if servers.reports and servers.reports[-1]["status"] == "scanned":
            servers.pending["pending"] = False
            done.set()
        return response

    async with httpx.AsyncClient(transport=httpx.MockTransport(transport)) as client:
        async with asyncio.TaskGroup() as group:
            worker = group.create_task(Worker(settings, client).run())
            await asyncio.wait_for(done.wait(), timeout=2)
            worker.cancel()
    assert len(servers.scans) == 1


async def test_verification_outage_never_restarts_a_completed_scan(
    settings: Settings, servers: Servers
) -> None:
    settings.navidrome_music_root = "/music"
    servers.pending["jobs"] = [
        {
            "id": "job1",
            "playlist_path": "Lists/Mix.m3u",
            "playlist_name": "Mix",
            "paths": ["A/1.opus"],
        }
    ]

    def request(req: httpx.Request) -> httpx.Response:
        if req.url.path.endswith("/getPlaylists"):
            return httpx.Response(503)
        return servers(req)

    async with httpx.AsyncClient(transport=httpx.MockTransport(request)) as client:
        await Worker(settings, client).sync_once()
    assert servers.reports[-1] == {
        "revision": 7,
        "status": "scanned",
        "jobs": [{"id": "job1", "status": "scanned"}],
    }
