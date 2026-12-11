"""Cookies management endpoints.

Handles YouTube Music authentication cookies in Netscape format.
Cookies enable access to private playlists and age-restricted content.
"""

import asyncio
import contextlib
import os
import tempfile
from pathlib import Path

from fastapi import APIRouter

from yubal_api.api.deps import CookiesFileDep
from yubal_api.api.exceptions import CookieValidationError
from yubal_api.schemas.cookies import (
    CookiesStatusResponse,
    CookiesUploadRequest,
    CookiesUploadResponse,
)

router = APIRouter(prefix="/cookies", tags=["cookies"])


def _validate_netscape_cookies(content: str) -> None:
    """Validate that content is in Netscape cookie format.

    Raises CookieValidationError if validation fails.
    """
    content = content.strip()
    if not content:
        raise CookieValidationError("Cookie file is empty")

    if "\x00" in content:
        raise CookieValidationError("Invalid cookie format. Expected a text file")

    # Netscape format: comment lines (# ...) and tab-separated cookie lines with
    # 7 fields (domain, flag, path, secure, expiry, name, value). "#HttpOnly_"
    # prefixes a real cookie line, it is not a comment.
    for line in content.splitlines():
        line = line.strip()
        if line.startswith("#HttpOnly_"):
            line = line.removeprefix("#HttpOnly_")
        elif not line or line.startswith("#"):
            continue
        if len(line.split("\t")) >= 7:
            return

    raise CookieValidationError(
        "Invalid cookie format. Expected Netscape format "
        "(tab-separated lines: domain, flag, path, secure, expiry, name, value)"
    )


def _write_cookies_file(cookies_file: Path, content: str) -> None:
    """Write the cookies file atomically, readable by the owner only.

    The file holds a logged-in YouTube session: it must never be observable
    half-written (a running download reads it) nor readable by other users.
    """
    cookies_file.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(dir=cookies_file.parent, prefix=".cookies-")
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as tmp:
            tmp.write(content)
        # mkstemp already creates the file with mode 0600 on POSIX
        os.replace(tmp_name, cookies_file)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(tmp_name)
        raise


@router.get("/status")
async def cookies_status(cookies_file: CookiesFileDep) -> CookiesStatusResponse:
    """Check if cookies file is configured."""
    exists = await asyncio.to_thread(cookies_file.exists)
    return CookiesStatusResponse(configured=exists)


@router.post("")
async def upload_cookies(
    body: CookiesUploadRequest,
    cookies_file: CookiesFileDep,
) -> CookiesUploadResponse:
    """Upload cookies.txt content (Netscape format).

    The cookie file enables downloading from private playlists
    and accessing age-restricted content on YouTube Music.
    """
    _validate_netscape_cookies(body.content)

    await asyncio.to_thread(_write_cookies_file, cookies_file, body.content)
    return CookiesUploadResponse(status="ok")


@router.delete("")
async def delete_cookies(cookies_file: CookiesFileDep) -> CookiesUploadResponse:
    """Delete the cookies file."""
    await asyncio.to_thread(cookies_file.unlink, missing_ok=True)
    return CookiesUploadResponse(status="ok")
