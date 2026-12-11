"""Tests for the cookies endpoints helpers."""

import os
import stat
from pathlib import Path

import pytest
from pydantic import ValidationError
from yubal_api.api.exceptions import CookieValidationError
from yubal_api.api.routes.cookies import (
    _validate_netscape_cookies,
    _write_cookies_file,
)
from yubal_api.schemas.cookies import MAX_COOKIES_LENGTH, CookiesUploadRequest

COOKIE_LINE = ".youtube.com\tTRUE\t/\tTRUE\t1893456000\tSID\tvalue"


class TestValidateNetscapeCookies:
    @pytest.mark.parametrize(
        "content",
        [
            f"# Netscape HTTP Cookie File\n{COOKIE_LINE}\n",
            f"{COOKIE_LINE}\n",
            # Host-only cookie: the domain does not start with a dot
            "music.youtube.com\tFALSE\t/\tTRUE\t0\tname\tvalue\n",
            f"# Netscape HTTP Cookie File\r\n#HttpOnly_{COOKIE_LINE}\r\n",
        ],
    )
    def test_accepts_netscape_files(self, content: str) -> None:
        _validate_netscape_cookies(content)

    @pytest.mark.parametrize(
        "content",
        [
            "",
            "   \n",
            # Passed the old "starts with # or ." check without any cookie
            "# Netscape HTTP Cookie File\n",
            "#!/bin/sh\nrm -rf /\n",
            ".not a cookie file",
            '{"cookies": []}',
            f"{COOKIE_LINE}\x00",
        ],
    )
    def test_rejects_everything_else(self, content: str) -> None:
        with pytest.raises(CookieValidationError):
            _validate_netscape_cookies(content)


class TestUploadRequest:
    def test_rejects_oversized_content(self) -> None:
        with pytest.raises(ValidationError):
            CookiesUploadRequest(content="x" * (MAX_COOKIES_LENGTH + 1))


class TestWriteCookiesFile:
    def test_creates_parent_and_replaces_content(self, tmp_path: Path) -> None:
        target = tmp_path / "ytdlp" / "cookies.txt"

        _write_cookies_file(target, "first\n")
        _write_cookies_file(target, "second\n")

        assert target.read_text(encoding="utf-8") == "second\n"
        # No temporary file is left behind
        assert [p.name for p in target.parent.iterdir()] == ["cookies.txt"]

    @pytest.mark.skipif(os.name != "posix", reason="POSIX permissions")
    def test_file_is_private_to_the_owner(self, tmp_path: Path) -> None:
        target = tmp_path / "cookies.txt"

        _write_cookies_file(target, COOKIE_LINE)

        assert stat.S_IMODE(target.stat().st_mode) == 0o600
