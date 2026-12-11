"""Cookies schemas."""

from typing import Literal

from pydantic import BaseModel, Field

# A full browser export of youtube.com cookies is a few kilobytes. The cap keeps
# an arbitrary request from being written to disk in its entirety.
MAX_COOKIES_LENGTH = 1024 * 1024


class CookiesStatusResponse(BaseModel):
    """Cookies status response model."""

    configured: bool


class CookiesUploadRequest(BaseModel):
    """Cookies upload request model."""

    content: str = Field(max_length=MAX_COOKIES_LENGTH)


class CookiesUploadResponse(BaseModel):
    """Cookies upload response model."""

    status: Literal["ok"]
