"""Worker-only configuration. Never load the API server's settings or .env."""

import re
from pathlib import Path, PurePosixPath

import httpx
from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_ignore_empty=True, hide_input_in_errors=True)

    yubal_url: str = "http://127.0.0.1:8000"
    yubal_import_key_file: Path
    navidrome_url: str
    navidrome_api_key_file: Path
    navidrome_settle_seconds: int = Field(default=30, ge=0)
    navidrome_library_id: int | None = Field(default=None, gt=0)
    navidrome_music_root: str | None = None
    navidrome_public_url: str | None = None
    navidrome_scan_timeout_seconds: float = Field(
        default=600, gt=0, allow_inf_nan=False
    )

    @field_validator("yubal_url", "navidrome_url", "navidrome_public_url")
    @classmethod
    def base_url(cls, value: str | None) -> str | None:
        if value is None:
            return None
        try:
            url = httpx.URL(value)
        except httpx.InvalidURL:
            raise ValueError("Invalid base URL") from None
        if (
            url.scheme not in {"http", "https"}
            or not url.host
            or url.userinfo
            or re.search(r"[?#\\\s]", value)
        ):
            raise ValueError("Expected HTTP(S) base URL without credentials or query")
        return str(url).rstrip("/")

    @field_validator("navidrome_music_root")
    @classmethod
    def absolute_root(cls, value: str | None) -> str | None:
        if value is None:
            return None
        path = PurePosixPath(value)
        if not path.is_absolute() or ".." in path.parts:
            raise ValueError("Expected an absolute Navidrome library path")
        return str(path)

    def keys(self) -> tuple[str, str]:
        token = self.yubal_import_key_file.read_text(encoding="utf-8").strip()
        key = self.navidrome_api_key_file.read_text(encoding="utf-8").strip()
        if (
            len(token) < 32
            or key == token
            or not all(re.fullmatch(r"[!-~]+", value) for value in (token, key))
        ):
            raise ValueError("Configure distinct keys, one per file")
        return token, key
