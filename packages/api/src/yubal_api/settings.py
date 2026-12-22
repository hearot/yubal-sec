"""Application settings using pydantic-settings."""

import tempfile
from datetime import tzinfo
from functools import cache
from pathlib import Path
from typing import Annotated, Any, Literal
from zoneinfo import ZoneInfo

from croniter import croniter
from pydantic import (
    BeforeValidator,
    Field,
    SecretStr,
    field_validator,
    model_validator,
)
from pydantic_settings import BaseSettings, SettingsConfigDict
from yubal import AudioCodec

LogLevel = Annotated[
    Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"],
    BeforeValidator(lambda v: v.upper() if isinstance(v, str) else v),
]


def _validate_timezone(v: str) -> str:
    """Validate timezone string by attempting to create ZoneInfo."""
    if isinstance(v, str):
        try:
            ZoneInfo(v)
        except KeyError as e:
            raise ValueError(f"Invalid timezone: {v}") from e
    return v


Timezone = Annotated[str, BeforeValidator(_validate_timezone)]


def _validate_cron_expression(v: str) -> str:
    """Validate cron expression using croniter."""
    if isinstance(v, str):
        if not croniter.is_valid(v):
            raise ValueError(f"Invalid cron expression: {v}")
    return v


CronExpression = Annotated[str, BeforeValidator(_validate_cron_expression)]


# A key chosen by the administrator must not be guessable
MIN_API_KEY_LENGTH = 32


def _read_secret_file(path: Path, variable: str) -> str:
    try:
        return path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as e:
        raise ValueError(f"cannot read {variable} ({path}): {e}") from e


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        hide_input_in_errors=True,
        env_prefix="YUBAL_",
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # Project root (required, set via YUBAL_ROOT)
    root: Path = Field(default_factory=Path, description="Project root directory")

    # Path settings (default to root-relative paths)
    data: Path = Field(default_factory=Path, description="Music library")
    config: Path = Field(default_factory=Path, description="Config directory")

    # Reverse proxy
    base_path: str = Field(
        default="",
        description="URL base path for reverse proxy subfolder deployment",
    )

    # Server settings
    host: str = Field(default="127.0.0.1", description="Server host")
    port: int = Field(default=8000, description="Server port")
    reload: bool = Field(default=False, description="Enable auto-reload")
    debug: bool = Field(default=False, description="Enable debug mode")
    log_level: LogLevel = Field(default="INFO", description="Log level")

    # Audio settings
    audio_format: AudioCodec = Field(
        default=AudioCodec.OPUS, description="Audio format"
    )
    audio_quality: str = Field(default="0", description="Audio quality (0 = best)")

    library_import_enabled: bool = False
    word_synced_lyrics: bool = False
    playlists_dir: str = "_Playlists"
    bot_key_file: Path | None = None
    import_key_file: Path | None = None

    @field_validator("playlists_dir")
    @classmethod
    def validate_playlists_dir(cls, v: str) -> str:
        v = v.replace("\\", "/")
        if ":" in v or any(s.strip() in {"", ".", ".."} for s in v.split("/")):
            raise ValueError(
                "Expected a relative playlist directory inside the music library"
            )
        return v

    @property
    def library_index_path(self) -> Path:
        return self.config / "library-index.sqlite"

    # Lyrics settings
    fetch_lyrics: bool = Field(default=True, description="Fetch lyrics from lrclib.net")
    ytmusic_lyrics_fallback: bool = Field(
        default=True,
        description="Fall back to YouTube Music lyrics when lrclib.net has no match",
    )

    # Filename settings
    ascii_filenames: bool = Field(
        default=False, description="Transliterate unicode to ASCII in filenames"
    )

    # UGC settings
    download_ugc: bool = Field(
        default=False,
        description="Download user-generated content tracks to _Unofficial",
    )

    # ReplayGain settings
    replaygain: bool = Field(
        default=True,
        description="Apply ReplayGain tags using rsgain",
    )

    # Temp directory
    temp: Path = Field(
        default_factory=lambda: Path(tempfile.gettempdir()) / "yubal",
        description="Temp directory for downloads",
    )

    # Authentication. On by default: without a password or an API key the API
    # answers nobody, rather than everybody.
    auth: bool = Field(
        default=True,
        description="Require a login or an API key (off: anyone may use the API)",
    )
    auth_password: SecretStr | None = Field(
        default=None, description="Password of the web interface"
    )
    auth_password_file: Path | None = Field(
        default=None, description="File holding the password of the web interface"
    )
    api_key: SecretStr | None = Field(
        default=None, description="API key for programs (bots, scripts)"
    )
    api_key_file: Path | None = Field(
        default=None, description="File holding API keys, one per line"
    )

    # Websites allowed to call the API from a browser. Browser extensions and
    # the web interface itself always are; "*" allows every website.
    cors_origins: list[str] = Field(
        default_factory=list, description="Websites allowed to call the API"
    )
    # Host names the server answers to (empty: any). Guards against DNS
    # rebinding when there is no login.
    allowed_hosts: list[str] = Field(
        default_factory=list, description="Host names the server answers to"
    )

    # Scheduler settings
    scheduler_enabled: bool = Field(
        default=True, description="Enable automatic scheduled sync"
    )
    scheduler_cron: CronExpression = Field(
        default="0 0 * * *",
        description="Cron expression for scheduled sync",
    )

    # Job execution
    job_timeout_seconds: int = Field(
        default=1800,
        ge=60,
        description="Job execution timeout in seconds",
    )

    # Timezone
    tz: Timezone = Field(default="UTC", description="Timezone for timestamps")

    @field_validator("audio_quality")
    @classmethod
    def validate_audio_quality(cls, v: str) -> str:
        """Reject non-numeric values at startup instead of when wiring services."""
        v = v.strip()
        if not v.isascii() or not v.isdigit():
            raise ValueError(
                "audio_quality must be a non-negative integer (0 = best, 10 = worst)"
            )
        return v

    @field_validator("cors_origins")
    @classmethod
    def normalize_origins(cls, v: list[str]) -> list[str]:
        """An origin has no trailing slash, whatever was pasted from a browser."""
        return [origin.strip().rstrip("/") for origin in v if origin.strip()]

    @field_validator("base_path")
    @classmethod
    def normalize_base_path(cls, v: str) -> str:
        """Normalize: leading /, no trailing /, bare / becomes empty."""
        v = v.strip().rstrip("/")
        if not v or v == "/":
            return ""
        if not v.startswith("/"):
            v = f"/{v}"
        return v

    @model_validator(mode="before")
    @classmethod
    def set_path_defaults(cls, data: Any) -> Any:
        """Set path defaults based on root before validation."""
        if not isinstance(data, dict):
            return data
        root = data.get("root")
        if not root:
            raise ValueError("YUBAL_ROOT environment variable is required")
        root = Path(root) if isinstance(root, str) else root
        if not data.get("data"):
            data["data"] = root / "data"
        if not data.get("config"):
            data["config"] = root / "config"
        return data

    @model_validator(mode="after")
    def validate_secrets(self) -> "Settings":
        """Fail at startup, with a clear message, on unusable secrets."""
        self.load_auth_password()
        if self.library_import_enabled and (
            not self.auth or self.import_key_file is None
        ):
            raise ValueError(
                "Library import requires authentication and YUBAL_IMPORT_KEY_FILE"
            )
        self.load_scoped_keys()
        return self

    def load_scoped_keys(self) -> dict[str, str]:
        unrestricted = self.load_api_keys()
        scoped = {}
        for role, path in (
            ("bot", self.bot_key_file),
            ("import", self.import_key_file),
        ):
            if path is None:
                continue
            key = _read_secret_file(path, f"YUBAL_{role.upper()}_KEY_FILE").strip()
            if len(key) < MIN_API_KEY_LENGTH or any(c.isspace() for c in key):
                raise ValueError(
                    f"Expected {role} key of at least {MIN_API_KEY_LENGTH} characters"
                )
            if key in scoped or key in unrestricted:
                raise ValueError("Each API role requires a distinct key")
            scoped[key] = role
        return scoped

    def load_auth_password(self) -> str | None:
        """The password of the web interface, or None if there is none."""
        inline = self.auth_password.get_secret_value() if self.auth_password else ""
        if self.auth_password_file is None:
            return inline or None
        if inline:
            raise ValueError(
                "set either YUBAL_AUTH_PASSWORD or YUBAL_AUTH_PASSWORD_FILE, not both"
            )
        password = _read_secret_file(
            self.auth_password_file, "YUBAL_AUTH_PASSWORD_FILE"
        ).strip("\r\n")
        if not password:
            raise ValueError("YUBAL_AUTH_PASSWORD_FILE is empty")
        return password

    def load_api_keys(self) -> list[str]:
        """The API keys given in the configuration."""
        keys: list[str] = []
        if self.api_key and self.api_key.get_secret_value().strip():
            keys.append(self.api_key.get_secret_value().strip())
        if self.api_key_file is not None:
            content = _read_secret_file(self.api_key_file, "YUBAL_API_KEY_FILE")
            keys.extend(
                line.strip()
                for line in content.splitlines()
                if line.strip() and not line.lstrip().startswith("#")
            )
        for key in keys:
            if len(key) < MIN_API_KEY_LENGTH or any(c.isspace() for c in key):
                raise ValueError(
                    f"API keys must be at least {MIN_API_KEY_LENGTH} characters "
                    "long, without spaces (try: openssl rand -base64 32)"
                )
        return keys

    @property
    def timezone(self) -> tzinfo:
        return ZoneInfo(self.tz)

    @property
    def ytdlp_dir(self) -> Path:
        return self.config / "ytdlp"

    @property
    def cookies_file(self) -> Path:
        return self.ytdlp_dir / "cookies.txt"

    @property
    def db_path(self) -> Path:
        return self.config / "yubal" / "yubal.db"

    @property
    def cache_path(self) -> Path:
        """Directory for extraction cache (same as db_path parent)."""
        return self.db_path.parent


@cache
def get_settings() -> Settings:
    """Get cached settings instance."""
    return Settings()
