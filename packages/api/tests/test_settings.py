"""Tests for application settings."""

import os
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from pydantic import ValidationError
from yubal_api.__main__ import _become_owner_of
from yubal_api.settings import Settings

# Common test paths
TEST_ROOT = Path("/tmp/test")
TEST_DATA = Path("/tmp/test/data")
TEST_CONFIG = Path("/tmp/test/config")


@pytest.fixture(autouse=True)
def _isolate_settings(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """Isolate tests from .env file and shell environment."""
    # Clear all YUBAL_* env vars
    for key in list(os.environ.keys()):
        if key.startswith("YUBAL_"):
            monkeypatch.delenv(key, raising=False)
    # Change to temp dir so Settings won't find .env file
    monkeypatch.chdir(tmp_path)


def _create_settings(**kwargs: Any) -> Settings:
    """Helper to create Settings with defaults for required fields."""
    defaults: dict[str, Any] = {
        "root": TEST_ROOT,
        "data": TEST_DATA,
        "config": TEST_CONFIG,
    }
    defaults.update(kwargs)
    return Settings(**defaults)


class TestLogLevel:
    """Tests for LogLevel type validation."""

    # Valid log levels
    @pytest.mark.parametrize(
        "level",
        ["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"],
    )
    def test_accepts_valid_uppercase_levels(self, level: str) -> None:
        """Should accept valid log levels in uppercase."""
        settings = _create_settings(log_level=level)
        assert settings.log_level == level

    # Case-insensitive input
    @pytest.mark.parametrize(
        ("input_level", "expected"),
        [
            ("debug", "DEBUG"),
            ("info", "INFO"),
            ("warning", "WARNING"),
            ("error", "ERROR"),
            ("critical", "CRITICAL"),
        ],
    )
    def test_normalizes_lowercase_to_uppercase(
        self, input_level: str, expected: str
    ) -> None:
        """Should normalize lowercase input to uppercase."""
        settings = _create_settings(log_level=input_level)
        assert settings.log_level == expected

    @pytest.mark.parametrize(
        ("input_level", "expected"),
        [
            ("Debug", "DEBUG"),
            ("Info", "INFO"),
            ("WaRnInG", "WARNING"),
            ("ErRoR", "ERROR"),
        ],
    )
    def test_normalizes_mixed_case_to_uppercase(
        self, input_level: str, expected: str
    ) -> None:
        """Should normalize mixed case input to uppercase."""
        settings = _create_settings(log_level=input_level)
        assert settings.log_level == expected

    # Invalid log levels
    @pytest.mark.parametrize(
        "invalid_level",
        ["VERBOSE", "TRACE", "WARN", "FATAL", "OFF", "ALL", "invalid", ""],
    )
    def test_rejects_invalid_levels(self, invalid_level: str) -> None:
        """Should reject invalid log levels."""
        with pytest.raises(ValidationError) as exc_info:
            _create_settings(log_level=invalid_level)

        errors = exc_info.value.errors()
        assert len(errors) == 1
        assert errors[0]["loc"] == ("log_level",)

    def test_default_log_level(self) -> None:
        """Should use INFO as default log level."""
        settings = _create_settings()
        assert settings.log_level == "INFO"


class TestRootRequired:
    """Tests for root directory requirement."""

    def test_raises_when_root_missing(self) -> None:
        """Should raise error when root is not provided."""
        with pytest.raises(
            ValidationError, match="YUBAL_ROOT environment variable is required"
        ):
            Settings(data=TEST_DATA, config=TEST_CONFIG)  # type: ignore[call-arg]


class TestPathDefaults:
    """Tests for path default values based on root."""

    def test_data_defaults_to_root_data(self) -> None:
        """Should default data to root/data."""
        settings = Settings(
            root=TEST_ROOT,
            config=TEST_CONFIG,
        )  # type: ignore[call-arg]
        assert settings.data == Path("/tmp/test/data")

    def test_config_defaults_to_root_config(self) -> None:
        """Should default config to root/config."""
        settings = Settings(
            root=TEST_ROOT,
            data=TEST_DATA,
        )  # type: ignore[call-arg]
        assert settings.config == Path("/tmp/test/config")


class TestTimezone:
    """Tests for timezone validation."""

    def test_valid_timezone(self) -> None:
        """Should accept valid timezone."""
        settings = _create_settings(tz="America/New_York")
        assert settings.tz == "America/New_York"
        assert str(settings.timezone) == "America/New_York"

    def test_utc_timezone(self) -> None:
        """Should accept UTC timezone."""
        settings = _create_settings(tz="UTC")
        assert settings.tz == "UTC"
        assert str(settings.timezone) == "UTC"

    def test_invalid_timezone_raises_on_construction(self) -> None:
        """Should raise ValidationError at construction for invalid timezone."""
        with pytest.raises(ValidationError) as exc_info:
            _create_settings(tz="Invalid/Timezone")

        errors = exc_info.value.errors()
        assert len(errors) == 1
        assert errors[0]["loc"] == ("tz",)


class TestCronExpression:
    """Tests for cron expression validation."""

    @pytest.mark.parametrize(
        "cron",
        [
            "0 * * * *",  # Every hour
            "*/30 * * * *",  # Every 30 minutes
            "0 */6 * * *",  # Every 6 hours
            "0 3 * * *",  # Daily at 3am
            "0 0 * * 0",  # Weekly on Sunday
            "0 0 1 * *",  # Monthly on 1st
        ],
    )
    def test_accepts_valid_cron_expressions(self, cron: str) -> None:
        """Should accept valid cron expressions."""
        settings = _create_settings(scheduler_cron=cron)
        assert settings.scheduler_cron == cron

    @pytest.mark.parametrize(
        "invalid_cron",
        [
            "invalid",
            "* * *",  # Too few fields
            "60 * * * *",  # Invalid minute (0-59)
            "* 25 * * *",  # Invalid hour (0-23)
            "",
        ],
    )
    def test_rejects_invalid_cron_expressions(self, invalid_cron: str) -> None:
        """Should reject invalid cron expressions."""
        with pytest.raises(ValidationError) as exc_info:
            _create_settings(scheduler_cron=invalid_cron)

        errors = exc_info.value.errors()
        assert len(errors) == 1
        assert errors[0]["loc"] == ("scheduler_cron",)

    def test_default_cron_expression(self) -> None:
        """Should use daily at midnight as default."""
        settings = _create_settings()
        assert settings.scheduler_cron == "0 0 * * *"


class TestBasePath:
    """Tests for base_path normalization."""

    def test_default_is_empty(self) -> None:
        settings = _create_settings()
        assert settings.base_path == ""

    @pytest.mark.parametrize(
        ("input_val", "expected"),
        [
            ("/yubal", "/yubal"),
            ("yubal", "/yubal"),
            ("/yubal/", "/yubal"),
            ("yubal/", "/yubal"),
            ("/", ""),
            ("", ""),
            ("  /yubal  ", "/yubal"),
            ("/a/b/c", "/a/b/c"),
            ("/a/b/c/", "/a/b/c"),
        ],
    )
    def test_normalizes_base_path(self, input_val: str, expected: str) -> None:
        settings = _create_settings(base_path=input_val)
        assert settings.base_path == expected


class TestAudioQuality:
    """Tests for audio_quality setting."""

    def test_default_audio_quality(self) -> None:
        """Should default to 0 (best quality)."""
        settings = _create_settings()
        assert settings.audio_quality == "0"

    def test_custom_audio_quality(self) -> None:
        """Should accept custom audio quality values."""
        settings = _create_settings(audio_quality="5")
        assert settings.audio_quality == "5"

    @pytest.mark.parametrize("invalid", ["best", "", "-1", "5.5", "0x10"])
    def test_rejects_non_integer_audio_quality(self, invalid: str) -> None:
        """Should fail at configuration time, not when services are created."""
        with pytest.raises(ValidationError):
            _create_settings(audio_quality=invalid)


class TestLyricsSettings:
    """Tests for lyrics-related settings."""

    def test_fetch_lyrics_default_true(self) -> None:
        assert _create_settings().fetch_lyrics is True

    def test_ytmusic_lyrics_fallback_default_true(self) -> None:
        assert _create_settings().ytmusic_lyrics_fallback is True

    def test_ytmusic_lyrics_fallback_env_override(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("YUBAL_ROOT", str(TEST_ROOT))
        monkeypatch.setenv("YUBAL_YTMUSIC_LYRICS_FALLBACK", "false")
        settings = Settings()
        assert settings.ytmusic_lyrics_fallback is False


@pytest.mark.skipif(not hasattr(os, "geteuid"), reason="POSIX users only")
@pytest.mark.parametrize("link", ["yubal.db", "."])
def test_the_key_command_does_not_follow_a_link_as_root(
    link: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The server owns this folder: a link there must not choose what root opens."""
    switched: list[int] = []
    monkeypatch.setattr(os, "geteuid", lambda: 0)
    monkeypatch.setattr(os, "setgroups", lambda _groups: None)
    monkeypatch.setattr(os, "setgid", lambda _gid: None)
    monkeypatch.setattr(os, "setuid", switched.append)
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    (elsewhere / "yubal.db").touch()
    folder = tmp_path / "yubal"
    if link == ".":
        folder.symlink_to(elsewhere)
    else:
        folder.mkdir()
        (folder / link).symlink_to(elsewhere / "yubal.db")

    with pytest.raises(SystemExit):
        _become_owner_of(folder / "yubal.db")
    assert switched == []


@pytest.mark.skipif(not hasattr(os, "geteuid"), reason="POSIX users only")
@pytest.mark.parametrize(
    ("server", "linked", "expected"),
    [
        (1000, False, [1000]),
        # The files behind the link are of root, the link is not
        (1000, True, [1000]),
        # The server runs as root: there is nobody else to become
        (0, False, []),
    ],
)
def test_the_key_command_becomes_the_owner_of_the_config_folder(
    server: int,
    linked: bool,
    expected: list[int],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Whoever owns the folder may replace what is in it, so they decide."""
    of_root = tmp_path / "root"
    config = tmp_path / "config"
    for folder in (of_root, config):
        (folder / "yubal").mkdir(parents=True)
        (folder / "yubal" / "yubal.db").touch()
    if linked:
        config.rename(tmp_path / "moved")
        config.symlink_to(of_root)

    def owned(path: Path, *, follow_symlinks: bool = True) -> Any:
        real = os.stat(path, follow_symlinks=follow_symlinks)
        folder = os.path.realpath(path.parent)
        place = os.path.realpath(path) if follow_symlinks else f"{folder}/{path.name}"
        uid = 0 if place.startswith(os.path.realpath(of_root)) else server
        return SimpleNamespace(st_mode=real.st_mode, st_uid=uid, st_gid=uid)

    switched: list[int] = []
    monkeypatch.setattr(os, "geteuid", lambda: 0)
    monkeypatch.setattr(os, "setgroups", lambda _groups: None)
    monkeypatch.setattr(os, "setgid", lambda _gid: None)
    monkeypatch.setattr(os, "setuid", switched.append)
    with monkeypatch.context() as patched:
        patched.setattr(Path, "stat", owned)
        patched.setattr(Path, "lstat", lambda p: owned(p, follow_symlinks=False))
        _become_owner_of(config / "yubal" / "yubal.db")
    assert switched == expected


@pytest.mark.skipif(not hasattr(os, "geteuid"), reason="POSIX users only")
@pytest.mark.parametrize("closed", ["config", "yubal", "yubal.db"])
def test_the_key_command_says_when_the_files_are_not_all_of_one_user(
    closed: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A short message, instead of a traceback of SQLite."""
    folder = tmp_path / "config"
    if closed != "config":
        folder /= "yubal"
    folder.mkdir(parents=True)
    if closed == "yubal.db":
        (folder / closed).touch()

    def owned(path: Path) -> Any:
        mode = os.lstat(path).st_mode
        return SimpleNamespace(st_mode=mode, st_uid=1000, st_gid=1000)

    with monkeypatch.context() as patched:
        patched.setattr(os, "geteuid", lambda: 0)
        patched.setattr(os, "setgroups", lambda _groups: None)
        patched.setattr(os, "setgid", lambda _gid: None)
        patched.setattr(os, "setuid", lambda _uid: None)
        patched.setattr(os, "access", lambda path, _mode: Path(path).name != closed)
        patched.setattr(Path, "lstat", owned)
        with pytest.raises(SystemExit):
            _become_owner_of(tmp_path / "config" / "yubal" / "yubal.db")
    assert "run this command as the user yubal runs as" in capsys.readouterr().err
