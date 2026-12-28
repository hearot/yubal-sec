"""Job execution orchestration service."""

import asyncio
import logging
from datetime import UTC, datetime
from functools import partial
from pathlib import Path
from typing import Any
from uuid import UUID

from yubal import AudioCodec, CancelToken

from yubal_api.domain.enums import JobSource, JobStatus, ProgressStep
from yubal_api.domain.job import ContentInfo, Job
from yubal_api.services.library import LibraryJournal, ScanItem
from yubal_api.services.protocols import JobExecutionStore
from yubal_api.services.subscription_service import SubscriptionService
from yubal_api.services.sync_service import SyncService

logger = logging.getLogger(__name__)

PROGRESS_COMPLETE = 100.0

# How long to wait for a timed-out job's worker thread to notice cancellation
# before releasing the queue slot anyway.
TIMEOUT_GRACE_SECONDS = 30.0


class JobExecutor:
    """Orchestrates job execution lifecycle.

    This executor manages background job execution with proper cleanup and
    cancellation support. Jobs run in a thread pool to avoid blocking the
    async event loop during I/O-heavy operations (yt-dlp downloads).

    Key Responsibilities:
        - Background task lifecycle (creation, tracking, cleanup)
        - Cancellation via CancelToken registry
        - Timeout enforcement via asyncio.timeout
        - Job queue continuation (starts next pending job when one completes)
        - Progress callback wiring to update job store

    Architecture Notes:
        - Uses JobExecutionStore protocol for persistence (ISP compliance)
        - CancelToken is the single source of truth for cancellation
        - Tasks are tracked in a set to prevent garbage collection
    """

    def __init__(
        self,
        job_store: JobExecutionStore,
        base_path: Path,
        audio_format: AudioCodec = AudioCodec.OPUS,
        audio_quality: int = 0,
        cookies_path: Path | None = None,
        fetch_lyrics: bool = True,
        ytmusic_lyrics_fallback: bool = True,
        apply_replaygain: bool = False,
        ascii_filenames: bool = False,
        download_ugc: bool = False,
        subscription_service: SubscriptionService | None = None,
        cache_path: Path | None = None,
        job_timeout: float = 1800,
        library: LibraryJournal | None = None,
        index_path: Path | None = None,
        word_synced_lyrics: bool = False,
        playlists_dir: str = "_Playlists",
    ) -> None:
        """Initialize the job executor.

        Args:
            job_store: Store for job persistence (protocol-based for testability).
            base_path: Base directory for downloaded files.
            audio_format: Target audio format (opus, mp3, m4a).
            audio_quality: Audio quality (0 = best, 10 = worst).
            cookies_path: Optional path to cookies.txt for authenticated requests.
            fetch_lyrics: Whether to fetch lyrics from lrclib.net.
            ytmusic_lyrics_fallback: Whether to fall back to YouTube Music lyrics
                when lrclib.net has no match.
            apply_replaygain: Whether to apply ReplayGain tags using rsgain.
            ascii_filenames: Whether to transliterate unicode to ASCII in filenames.
            download_ugc: Whether to download UGC tracks to _Unofficial folder.
            subscription_service: Optional service to update subscription metadata.
            cache_path: Optional directory for extraction cache.
            job_timeout: Maximum execution time per job in seconds.
        """
        self._job_store = job_store
        self._base_path = base_path
        self._audio_format = audio_format
        self._audio_quality = audio_quality
        self._cookies_path = cookies_path
        self._fetch_lyrics = fetch_lyrics
        self._ytmusic_lyrics_fallback = ytmusic_lyrics_fallback
        self._apply_replaygain = apply_replaygain
        self._ascii_filenames = ascii_filenames
        self._download_ugc = download_ugc
        self._subscription_service = subscription_service
        self._cache_path = cache_path
        self._job_timeout = job_timeout
        self._library = library
        self._index_path = index_path
        self._word_synced_lyrics = word_synced_lyrics
        self._playlists_dir = playlists_dir

        # Track background tasks to prevent GC during execution
        self._background_tasks: set[asyncio.Task[Any]] = set()
        # Map job_id -> CancelToken for cancellation support
        self._cancel_tokens: dict[str, CancelToken] = {}

    def create_and_start_job(
        self,
        url: str,
        max_items: int | None = None,
        source: JobSource = JobSource.MANUAL,
        subscription_id: UUID | None = None,
        *,
        retry_ids: list[str] | None = None,
        smart_playlists: list[str] | None = None,
    ) -> Job | None:
        """Create a new job and start it if ready.

        This is the primary entry point for job creation. It handles:
        - Creating the job with proper audio format from settings
        - Starting the job if a slot is available

        Args:
            url: The URL to download content from.
            max_items: Maximum number of items to download (None for all).
            source: Source of the job (manual API call or scheduler).
            subscription_id: Optional subscription that triggered this job.

        Returns:
            The created Job, or None if queue is full.
        """
        result = self._job_store.create(
            url, self._audio_format, max_items, source, subscription_id
        )
        if result is None:
            return None

        job, should_start = result
        job.retry_ids = retry_ids
        job.smart_playlists = smart_playlists
        if should_start:
            self.start_job(job)

        return job

    def start_job(self, job: Job) -> None:
        """Start a job as a background task.

        The task is tracked to prevent garbage collection and will
        automatically trigger the next pending job when complete.

        Args:
            job: The job to start executing.
        """
        # Register the cancel token before the task is scheduled: a cancel
        # request that arrives before the task's first step must still stop it.
        self._cancel_tokens[job.id] = CancelToken()
        task = asyncio.create_task(
            self._run_job(
                job.id,
                job.url,
                job.max_items,
                job.subscription_id,
                job.retry_ids,
                job.smart_playlists,
            ),
            name=f"job-{job.id[:8]}",  # Helpful for debugging
        )
        self._background_tasks.add(task)
        task.add_done_callback(self._background_tasks.discard)

    def cancel_job(self, job_id: str) -> bool:
        """Signal cancellation for a running job.

        This sets the cancel token which will be checked during download.
        The actual job status update happens in _run_job when it detects
        the cancellation.

        Args:
            job_id: ID of the job to cancel.

        Returns:
            True if a cancel token existed (job was running), False otherwise.
        """
        token = self._cancel_tokens.get(job_id)
        if token is None:
            return False

        token.cancel()
        logger.info("Job cancellation requested: %s", job_id[:8])
        return True

    def cancel_all_jobs(self) -> int:
        """Cancel all running jobs. Used during shutdown.

        Returns:
            Number of jobs that were signalled for cancellation.
        """
        tokens = list(self._cancel_tokens.values())
        for token in tokens:
            token.cancel()
        return len(tokens)

    async def _run_job(
        self,
        job_id: str,
        url: str,
        max_items: int | None = None,
        subscription_id: UUID | None = None,
        retry_ids: list[str] | None = None,
        smart_playlists: list[str] | None = None,
    ) -> None:
        """Background task that runs the sync operation."""
        cancel_token = self._cancel_tokens.setdefault(job_id, CancelToken())
        worker: asyncio.Future[Any] | None = None
        recording = False

        try:
            # Check cancellation before starting (CancelToken is single source of truth)
            if cancel_token.is_cancelled:
                return

            async with asyncio.timeout(self._job_timeout):
                self._job_store.transition(
                    job_id,
                    JobStatus.FETCHING_INFO,
                    started_at=datetime.now(UTC),
                )

                # Create progress callback that updates job store
                loop = asyncio.get_running_loop()

                def on_progress(
                    step: ProgressStep,
                    _message: str,
                    progress: float | None,
                    details: dict[str, Any] | None,
                ) -> None:
                    if cancel_token.is_cancelled:
                        return

                    status = self._step_to_status(step)
                    content_info = (
                        self._parse_content_info(details) if details else None
                    )

                    # Skip terminal states - handled by result
                    if status in (JobStatus.COMPLETED, JobStatus.FAILED):
                        return

                    loop.call_soon_threadsafe(
                        partial(
                            self._job_store.transition,
                            job_id,
                            status,
                            progress=progress,
                            content_info=content_info,
                        )
                    )

                def before_library_write() -> None:
                    # Download progress arrives after publication. Persist the
                    # recovery marker synchronously before the first attempt.
                    nonlocal recording
                    if self._library:
                        self._library.begin(job_id)
                        recording = True

                # Run sync in thread pool
                sync_service = SyncService(
                    self._base_path,
                    self._audio_format,
                    self._cookies_path,
                    self._fetch_lyrics,
                    self._ytmusic_lyrics_fallback,
                    self._apply_replaygain,
                    self._ascii_filenames,
                    self._download_ugc,
                    self._cache_path,
                    self._audio_quality,
                    playlists_dir=self._playlists_dir,
                    word_synced_lyrics=self._word_synced_lyrics,
                    index_path=self._index_path,
                    smart_playlists=smart_playlists,
                    retry_ids=retry_ids,
                    before_library_write=before_library_write,
                )
                worker = asyncio.ensure_future(
                    asyncio.to_thread(
                        sync_service.run,
                        url,
                        on_progress,
                        cancel_token,
                        max_items,
                    )
                )
                # Shielded: a timeout must not detach us from the worker thread,
                # which keeps running until it observes the cancel token.
                result = await asyncio.shield(worker)

                files = result.files
                changed = files is not None and any(
                    files.library_changes.model_dump().values()
                )
                if self._library and result.success:
                    item = None
                    if files and changed:
                        path = files.m3u_path
                        item = ScanItem(
                            id=job_id,
                            directories=files.changed_directories,
                            playlist_path=path.relative_to(self._base_path).as_posix()
                            if path
                            and path.is_relative_to(self._base_path)
                            and not files.playlist_preserved
                            else None,
                            playlist_name=files.playlist_name,
                            paths=files.playlist_tracks,
                        )
                    self._library.finish(job_id, item)
                    recording = False

                # Handle result (cancelled status already set by cancel_job API)
                if cancel_token.is_cancelled:
                    pass  # Status already set, cleanup happens in finally block
                elif result.success:
                    self._job_store.transition(
                        job_id,
                        JobStatus.COMPLETED,
                        progress=PROGRESS_COMPLETE,
                        content_info=result.content_info,
                        download_stats=result.download_stats,
                        files=files,
                        import_pending=changed and self._library is not None,
                    )
                    # Update subscription metadata with latest info from YouTube Music
                    if (
                        self._subscription_service
                        and subscription_id
                        and result.content_info
                        and result.content_info.title
                    ):
                        self._subscription_service.update(
                            subscription_id,
                            {
                                "name": result.content_info.title,
                                "thumbnail_url": result.content_info.thumbnail_url,
                            },
                        )
                else:
                    error_msg = result.error or "Unknown error"
                    self._job_store.transition(job_id, JobStatus.FAILED)
                    logger.error("Job %s failed: %s", job_id[:8], error_msg)

        except TimeoutError:
            logger.warning(
                "Job %s timed out after %d seconds", job_id[:8], self._job_timeout
            )
            cancel_token.cancel()
            self._job_store.transition(job_id, JobStatus.FAILED)
            await self._wait_for_worker(job_id, worker)

        except asyncio.CancelledError:
            # Task cancelled (shutdown): tell the worker thread to stop too.
            cancel_token.cancel()
            raise

        except Exception as e:
            # First the state: a job left open keeps the library import waiting.
            self._job_store.transition(job_id, JobStatus.FAILED)
            logger.exception("Job %s failed with error: %s", job_id[:8], e)

        finally:
            if self._library and recording:
                # A failed or interrupted job may have already published audio.
                try:
                    self._library.enqueue(ScanItem(id=job_id))
                except Exception:
                    logger.exception("Could not record interrupted library write")
            self._cancel_tokens.pop(job_id, None)

            # Release active job slot AFTER cleanup, then start next
            # This ensures no concurrent downloads
            self._job_store.release_active(job_id)
            self._start_next_pending()

    @staticmethod
    async def _wait_for_worker(job_id: str, worker: asyncio.Future[Any] | None) -> None:
        """Wait for a cancelled worker thread to stop, up to a grace period.

        Threads cannot be killed, so after a timeout the download keeps running
        until it checks the cancel token. Releasing the queue slot before that
        would let the next job overlap with it (and its ``.part`` cleanup).
        """
        if worker is None or worker.done():
            return
        _done, pending = await asyncio.wait({worker}, timeout=TIMEOUT_GRACE_SECONDS)
        if pending:
            logger.warning(
                "Job %s is still running %d seconds after its timeout",
                job_id[:8],
                int(TIMEOUT_GRACE_SECONDS),
            )
        elif not worker.cancelled():
            worker.exception()  # Retrieve it: the job is already marked failed

    @staticmethod
    def _step_to_status(step: ProgressStep) -> JobStatus:
        """Map progress step to job status."""
        return {
            ProgressStep.FETCHING_INFO: JobStatus.FETCHING_INFO,
            ProgressStep.DOWNLOADING: JobStatus.DOWNLOADING,
            ProgressStep.IMPORTING: JobStatus.IMPORTING,
            ProgressStep.COMPLETED: JobStatus.COMPLETED,
            ProgressStep.FAILED: JobStatus.FAILED,
        }.get(step, JobStatus.DOWNLOADING)

    @staticmethod
    def _parse_content_info(details: dict[str, Any]) -> ContentInfo | None:
        """Extract content info from details dict."""
        if data := details.get("content_info"):
            try:
                return ContentInfo(**data)
            except (TypeError, ValueError) as e:
                logger.warning("Failed to parse content info: %s", e)
        return None

    def _start_next_pending(self) -> None:
        """Start the next pending job if any."""
        if next_job := self._job_store.pop_next_pending():
            self.start_job(next_job)
