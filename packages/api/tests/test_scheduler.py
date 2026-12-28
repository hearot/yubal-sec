"""Tests for the scheduler service."""

import asyncio
from datetime import UTC, datetime, timedelta
from unittest.mock import MagicMock
from zoneinfo import ZoneInfo

import pytest
from yubal_api.services.scheduler import Scheduler


@pytest.fixture
def scheduler(mock_settings: MagicMock) -> Scheduler:
    """Create scheduler with mocked dependencies."""
    subscription_service = MagicMock()
    job_executor = MagicMock()
    return Scheduler(subscription_service, job_executor, mock_settings)


class TestGetNextRunTime:
    """Tests for _get_next_run_time calculation."""

    def test_calculates_next_run_in_utc(
        self, scheduler: Scheduler, mock_settings: MagicMock
    ) -> None:
        """Should calculate next run time and return in UTC."""
        mock_settings.scheduler_cron = "0 * * * *"  # Every hour
        mock_settings.timezone = ZoneInfo("UTC")

        next_run = scheduler._get_next_run_time()

        assert next_run.tzinfo == UTC
        assert next_run > datetime.now(UTC)
        # Should be at minute 0 (top of hour)
        assert next_run.minute == 0
        assert next_run.second == 0

    def test_respects_configured_timezone(
        self, scheduler: Scheduler, mock_settings: MagicMock
    ) -> None:
        """Should evaluate cron in configured timezone."""
        # Set timezone to UTC+1
        tz = ZoneInfo("Europe/Paris")
        mock_settings.timezone = tz
        mock_settings.scheduler_cron = "0 */6 * * *"  # Every 6 hours

        next_run = scheduler._get_next_run_time()

        # Result should be in UTC
        assert next_run.tzinfo == UTC

        # Convert to local timezone to verify cron was evaluated correctly
        next_run_local = next_run.astimezone(tz)
        # Should be at hour 0, 6, 12, or 18 in local time
        assert next_run_local.hour in (0, 6, 12, 18)
        assert next_run_local.minute == 0

    def test_next_run_is_in_future(
        self, scheduler: Scheduler, mock_settings: MagicMock
    ) -> None:
        """Should always return a future time."""
        mock_settings.scheduler_cron = "* * * * *"  # Every minute
        mock_settings.timezone = ZoneInfo("UTC")

        next_run = scheduler._get_next_run_time()

        assert next_run > datetime.now(UTC)

    def test_different_timezones_produce_different_utc_times(
        self, mock_settings: MagicMock
    ) -> None:
        """Same cron in different timezones should produce different UTC times."""
        subscription_service = MagicMock()
        job_executor = MagicMock()

        # Scheduler with UTC
        mock_settings.timezone = ZoneInfo("UTC")
        mock_settings.scheduler_cron = "0 12 * * *"  # Noon
        scheduler_utc = Scheduler(subscription_service, job_executor, mock_settings)
        next_utc = scheduler_utc._get_next_run_time()

        # Scheduler with Tokyo (UTC+9)
        mock_settings_tokyo = MagicMock()
        mock_settings_tokyo.scheduler_enabled = True
        mock_settings_tokyo.scheduler_cron = "0 12 * * *"  # Noon
        mock_settings_tokyo.timezone = ZoneInfo("Asia/Tokyo")
        scheduler_tokyo = Scheduler(
            subscription_service, job_executor, mock_settings_tokyo
        )
        next_tokyo = scheduler_tokyo._get_next_run_time()

        # Noon in Tokyo is 3am UTC, noon in UTC is 12pm UTC
        # They should differ by ~9 hours (depending on current time)
        diff = abs((next_utc - next_tokyo).total_seconds())
        # Allow for day wraparound - diff should be ~9h or ~15h (24-9)
        assert diff in range(8 * 3600, 10 * 3600) or diff in range(14 * 3600, 16 * 3600)

    def test_after_skips_the_slot_that_already_ran(
        self, scheduler: Scheduler, mock_settings: MagicMock
    ) -> None:
        """A slot that just ran must not be returned again."""
        mock_settings.scheduler_cron = "0 * * * *"
        mock_settings.timezone = ZoneInfo("UTC")

        first = scheduler._get_next_run_time()
        # Waking up slightly early leaves "now" before the slot that just ran
        second = scheduler._get_next_run_time(after=first)

        assert second == first + timedelta(hours=1)


@pytest.mark.enable_socket
class TestRunLoop:
    """Tests for the scheduler loop."""

    @pytest.mark.asyncio
    async def test_loop_survives_a_failed_sync(
        self, scheduler: Scheduler, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """One failing run must not stop the following ones."""
        calls = 0
        second_call = asyncio.Event()

        async def failing_sync() -> list[str]:
            nonlocal calls
            calls += 1
            if calls >= 2:
                second_call.set()
            raise RuntimeError("database is locked")

        # Always due: the loop syncs on every iteration
        monkeypatch.setattr(
            scheduler,
            "_get_next_run_time",
            lambda after=None: datetime.now(UTC) - timedelta(seconds=1),
        )
        monkeypatch.setattr(scheduler, "_sync_all_enabled", failing_sync)

        scheduler.start()
        try:
            await asyncio.wait_for(second_call.wait(), timeout=5)
            assert scheduler.is_running
        finally:
            await scheduler.stop()


@pytest.mark.usefixtures("server_logging")
def test_a_playlist_title_with_markup_does_not_stop_the_other_syncs(
    mock_settings: MagicMock,
) -> None:
    """The names of the subscriptions follow YouTube, so strangers choose them."""
    subscriptions = [MagicMock(), MagicMock(), MagicMock()]
    for subscription, name in zip(
        subscriptions, ["Mix [/b]", "Second", "Third"], strict=True
    ):
        subscription.name = name
    service, executor = MagicMock(), MagicMock()
    service.list.return_value = subscriptions
    executor.create_and_start_job.return_value.id = "0123456789"

    assert len(Scheduler(service, executor, mock_settings).sync_all()) == 3
