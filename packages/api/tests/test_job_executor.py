"""Tests for JobExecutor timeout enforcement."""

import asyncio
import logging
import threading
import time
from typing import Any
from uuid import UUID

import pytest
from yubal import AudioCodec
from yubal_api.domain.enums import JobSource, JobStatus
from yubal_api.domain.job import Job
from yubal_api.services.job_executor import JobExecutor
from yubal_api.services.sync_service import SyncResult, SyncService


class FakeJobStore:
    """Minimal fake implementing the JobExecutionStore protocol."""

    def __init__(self) -> None:
        self.transitions: list[tuple[str, JobStatus]] = []
        self.released: list[str] = []
        self._pending: list[Job] = []

    def create(
        self,
        url: str,
        audio_format: AudioCodec = AudioCodec.OPUS,
        max_items: int | None = None,
        source: JobSource = JobSource.MANUAL,
        subscription_id: UUID | None = None,
    ) -> tuple[Job, bool] | None:
        job = Job(id="test-job", url=url, audio_format=audio_format)
        return job, True

    def transition(self, job_id: str, status: JobStatus, **kwargs: Any) -> Job:
        self.transitions.append((job_id, status))
        return Job(id=job_id, url="", audio_format=AudioCodec.OPUS, status=status)

    def pop_next_pending(self) -> Job | None:
        return self._pending.pop(0) if self._pending else None

    def release_active(self, job_id: str) -> bool:
        self.released.append(job_id)
        return True


@pytest.mark.enable_socket
class TestExecutorTimeout:
    """Tests for timeout enforcement in _run_job."""

    @pytest.fixture
    def store(self) -> FakeJobStore:
        return FakeJobStore()

    @pytest.fixture
    def executor(self, store: FakeJobStore, tmp_path: Any) -> JobExecutor:
        return JobExecutor(job_store=store, base_path=tmp_path, job_timeout=0.1)

    @pytest.mark.asyncio
    async def test_timeout_triggers_cancellation_and_fails_job(
        self,
        executor: JobExecutor,
        store: FakeJobStore,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """Timeout should mark job FAILED and trigger cancel token."""

        worker_finished = threading.Event()

        def blocking_run(*_args: Any, **_kwargs: Any) -> SyncResult:
            time.sleep(0.5)
            worker_finished.set()
            return SyncResult(success=True)

        monkeypatch.setattr(
            "yubal_api.services.job_executor.SyncService.run",
            blocking_run,
        )

        await executor._run_job("test-job", "https://example.com")

        # Should have transitioned to FETCHING_INFO then FAILED
        statuses = [s for _, s in store.transitions]
        assert JobStatus.FETCHING_INFO in statuses
        assert statuses[-1] == JobStatus.FAILED

        # Cancel token cleaned up in finally
        assert "test-job" not in executor._cancel_tokens

        # Active slot should have been released
        assert "test-job" in store.released

        # ...but only once the worker thread had stopped: releasing earlier
        # would let the next job run alongside the timed-out one.
        assert worker_finished.is_set()

    @pytest.mark.asyncio
    async def test_normal_completion_within_timeout(
        self,
        executor: JobExecutor,
        store: FakeJobStore,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """Job finishing before timeout should complete normally."""

        def fast_run(*_args: Any, **_kwargs: Any) -> SyncResult:
            return SyncResult(success=True)

        monkeypatch.setattr(
            "yubal_api.services.job_executor.SyncService.run",
            fast_run,
        )

        await executor._run_job("test-job", "https://example.com")

        statuses = [s for _, s in store.transitions]
        assert JobStatus.COMPLETED in statuses
        assert JobStatus.FAILED not in statuses
        assert "test-job" in store.released


@pytest.mark.enable_socket
class TestExecutorAudioQuality:
    """Tests for audio_quality propagation through JobExecutor to SyncService."""

    @pytest.fixture
    def store(self) -> FakeJobStore:
        return FakeJobStore()

    @pytest.mark.asyncio
    async def test_audio_quality_passed_to_sync_service(
        self,
        store: FakeJobStore,
        tmp_path: Any,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """audio_quality should be forwarded to SyncService."""
        executor = JobExecutor(job_store=store, base_path=tmp_path, audio_quality=5)

        captured_quality: list[int] = []

        original_init = SyncService.__init__

        def spy_init(self: Any, *args: Any, **kwargs: Any) -> None:
            original_init(self, *args, **kwargs)
            captured_quality.append(self.audio_quality)

        monkeypatch.setattr(
            "yubal_api.services.job_executor.SyncService.__init__",
            spy_init,
        )
        monkeypatch.setattr(
            "yubal_api.services.job_executor.SyncService.run",
            lambda *a, **kw: SyncResult(success=True),
        )

        await executor._run_job("test-job", "https://example.com")

        assert captured_quality == [5]

    @pytest.mark.asyncio
    async def test_audio_quality_defaults_to_zero(
        self,
        store: FakeJobStore,
        tmp_path: Any,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """audio_quality should default to 0 (best) when not specified."""
        executor = JobExecutor(job_store=store, base_path=tmp_path)

        captured_quality: list[int] = []

        original_init = SyncService.__init__

        def spy_init(self: Any, *args: Any, **kwargs: Any) -> None:
            original_init(self, *args, **kwargs)
            captured_quality.append(self.audio_quality)

        monkeypatch.setattr(
            "yubal_api.services.job_executor.SyncService.__init__",
            spy_init,
        )
        monkeypatch.setattr(
            "yubal_api.services.job_executor.SyncService.run",
            lambda *a, **kw: SyncResult(success=True),
        )

        await executor._run_job("test-job", "https://example.com")

        assert captured_quality == [0]


@pytest.mark.enable_socket
class TestExecutorCancellation:
    """Tests for cancellation requested around job start."""

    @pytest.mark.asyncio
    async def test_cancel_before_task_starts_skips_the_download(
        self, tmp_path: Any, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A cancel arriving before the task's first step must still apply."""
        store = FakeJobStore()
        executor = JobExecutor(job_store=store, base_path=tmp_path)
        runs: list[str] = []

        def recording_run(_self: SyncService, url: str, *_args: Any) -> SyncResult:
            runs.append(url)
            return SyncResult(success=True)

        monkeypatch.setattr(
            "yubal_api.services.job_executor.SyncService.run", recording_run
        )

        job = Job(id="test-job", url="https://example.com")
        executor.start_job(job)
        # The task has been created but has not run yet
        assert executor.cancel_job(job.id) is True

        await asyncio.gather(*executor._background_tasks)

        assert runs == []
        assert job.id in store.released
        assert job.id not in executor._cancel_tokens


@pytest.mark.enable_socket
@pytest.mark.usefixtures("server_logging")
class TestExecutorLogging:
    """A title is chosen by strangers: it must not decide how a job ends."""

    @pytest.mark.asyncio
    @pytest.mark.parametrize("title", ["Song [/b]", "Song [/]", "[red]Song"])
    async def test_a_title_with_markup_does_not_stop_the_job(
        self, title: str, tmp_path: Any, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        store = FakeJobStore()
        executor = JobExecutor(job_store=store, base_path=tmp_path)

        def run(*_args: Any, **_kwargs: Any) -> SyncResult:
            log = logging.getLogger("yubal.services.download_service")
            log.info("%s - %s", "Artist", title)
            return SyncResult(success=True)

        monkeypatch.setattr("yubal_api.services.job_executor.SyncService.run", run)
        await executor._run_job("test-job", "https://example.com")

        assert store.transitions[-1] == ("test-job", JobStatus.COMPLETED)

    @pytest.mark.asyncio
    @pytest.mark.parametrize("raised", [True, False])
    async def test_a_job_fails_even_if_its_error_cannot_be_logged(
        self, raised: bool, tmp_path: Any, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        store = FakeJobStore()
        executor = JobExecutor(job_store=store, base_path=tmp_path)
        when_logged: list[tuple[str, JobStatus]] = []

        def run(*_args: Any, **_kwargs: Any) -> SyncResult:
            if raised:
                raise RuntimeError("no such tag: [/b]")
            return SyncResult(success=False, error="no such tag: [/b]")

        def broken(*_args: Any, **_kwargs: Any) -> None:
            when_logged.append(store.transitions[-1])
            raise ValueError("the log is broken")

        monkeypatch.setattr("yubal_api.services.job_executor.SyncService.run", run)
        for method in ("error", "exception"):
            monkeypatch.setattr(
                f"yubal_api.services.job_executor.logger.{method}", broken
            )
        with pytest.raises(ValueError, match="the log is broken"):
            await executor._run_job("test-job", "https://example.com")

        # Already at the first message: the state does not depend on the log
        assert when_logged[0] == ("test-job", JobStatus.FAILED)
        assert store.transitions[-1] == ("test-job", JobStatus.FAILED)
        assert store.released == ["test-job"]
