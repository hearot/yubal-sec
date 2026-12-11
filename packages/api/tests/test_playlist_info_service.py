"""Tests for PlaylistInfoService."""

from pathlib import Path

import pytest
from yubal_api.services import playlist_info_service
from yubal_api.services.playlist_info_service import PlaylistInfoService


class FakeClient:
    """Stands in for YTMusicClient, recording the cookies it was built with."""

    def __init__(self, cookies_path: Path | None = None) -> None:
        self.cookies_path = cookies_path


@pytest.fixture(autouse=True)
def _fake_client(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(playlist_info_service, "YTMusicClient", FakeClient)


def cookies_in_use(service: PlaylistInfoService) -> Path | None:
    """The cookies file the current client of the service was built with."""
    client = service._client
    assert isinstance(client, FakeClient)
    return client.cookies_path


class TestCookiesRefresh:
    """The service outlives cookie uploads and deletions made at runtime."""

    def test_no_cookies_file(self, tmp_path: Path) -> None:
        service = PlaylistInfoService(cookies_path=tmp_path / "cookies.txt")

        assert cookies_in_use(service) is None

    def test_uploaded_cookies_are_picked_up(self, tmp_path: Path) -> None:
        cookies = tmp_path / "cookies.txt"
        service = PlaylistInfoService(cookies_path=cookies)
        anonymous = service._client

        cookies.write_text("cookies", encoding="utf-8")

        assert service._client is not anonymous
        assert cookies_in_use(service) == cookies

    def test_deleted_cookies_are_dropped(self, tmp_path: Path) -> None:
        cookies = tmp_path / "cookies.txt"
        cookies.write_text("cookies", encoding="utf-8")
        service = PlaylistInfoService(cookies_path=cookies)
        assert cookies_in_use(service) == cookies

        cookies.unlink()

        assert cookies_in_use(service) is None

    def test_client_is_reused_while_cookies_are_unchanged(self, tmp_path: Path) -> None:
        cookies = tmp_path / "cookies.txt"
        cookies.write_text("cookies", encoding="utf-8")
        service = PlaylistInfoService(cookies_path=cookies)

        assert service._client is service._client
