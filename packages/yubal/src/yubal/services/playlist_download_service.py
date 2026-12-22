"""High-level playlist download pipeline."""

import logging
from collections.abc import Callable, Generator, Iterator
from contextlib import nullcontext
from pathlib import Path

from yubal.client import YTMusicClient, YTMusicProtocol
from yubal.config import PlaylistDownloadConfig
from yubal.exceptions import CancellationError
from yubal.lib.m3u import published_playlist
from yubal.models.cancel import CancelToken
from yubal.models.enums import ContentKind, DownloadStatus, SkipReason
from yubal.models.progress import ExtractProgress, PlaylistProgress
from yubal.models.results import (
    DownloadResult,
    LibraryChanges,
    PlaylistDownloadResult,
    aggregate_skip_reasons,
)
from yubal.models.track import PlaylistInfo, TrackMetadata
from yubal.services.artifacts import (
    ArtifactPaths,
    PlaylistArtifactsProtocol,
    PlaylistArtifactsService,
)
from yubal.services.cache import ExtractionCache
from yubal.services.download_service import DownloadService
from yubal.services.extractor import MetadataExtractorService
from yubal.services.replaygain import ReplayGainProtocol, ReplayGainService
from yubal.utils.playlist import is_library_track

logger = logging.getLogger(__name__)


class PlaylistDownloadService:
    """High-level orchestration service for complete playlist downloads.

    Pipeline Overview:
    ==================
    1. download_playlist() - Main entry point: orchestrates four-phase pipeline
                   and yields progress updates after each track/milestone
    2. _execute_extraction_phase() - Phase 1: Extracts all track metadata from
                   YouTube Music playlist, yielding progress after each track
    3. _execute_download_phase() - Phase 2: Downloads all tracks to disk using
                   yt-dlp, yielding progress after each download completion
    4. _normalize_phase() - Phase 3: Applies ReplayGain tags using
                   rsgain (optional, only if apply_replaygain is enabled)
    5. _compose_phase() - Phase 4: Saves cover art and publishes playlists
    6. _build_final_result() - Constructs the final result object with all
                   download outcomes and artifact paths

    This service provides the recommended high-level interface for playlist
    downloads. It handles the complete workflow: extraction, downloading, and
    artifact generation. Use this when you want a complete, production-ready
    playlist download experience.

    For lower-level control, use the individual services directly
    (MetadataExtractorService, DownloadService, PlaylistArtifactsService).

    Example:
        >>> from yubal import create_playlist_downloader
        >>> from yubal.config import PlaylistDownloadConfig, DownloadConfig
        >>>
        >>> config = PlaylistDownloadConfig(
        ...     download=DownloadConfig(base_path=Path("./music"))
        ... )
        >>> service = create_playlist_downloader(config)
        >>>
        >>> # With progress updates
        >>> for progress in service.download_playlist(url):
        ...     print(f"[{progress.phase}] {progress.current}/{progress.total}")
        >>> result = service.get_result()
        >>> print(f"Downloaded: {result.success_count}")
        >>>
        >>> # Or all at once
        >>> result = service.download_playlist_all(url)
    """

    def __init__(
        self,
        config: PlaylistDownloadConfig,
        *,
        client: YTMusicProtocol | None = None,
        extractor: MetadataExtractorService | None = None,
        downloader: DownloadService | None = None,
        composer: PlaylistArtifactsProtocol | None = None,
        replaygain: ReplayGainProtocol | None = None,
        cookies_path: Path | None = None,
    ) -> None:
        """Initialize the service.

        Args:
            config: Playlist download configuration.
            client: Optional YTMusic client (creates default if not provided).
            extractor: Optional extractor (creates from client if not provided).
            downloader: Optional downloader (creates from config if not provided).
            composer: Optional composer (creates default if not provided).
            replaygain: Optional ReplayGain service (creates default if not provided).
            cookies_path: Optional path to cookies.txt for authentication.
        """
        self._config = config

        # Create client if needed
        if client is None:
            client = YTMusicClient(cookies_path=cookies_path)

        # Create services
        self._extractor = extractor or MetadataExtractorService(
            client, download_ugc=config.download.download_ugc
        )
        self._downloader = downloader or DownloadService(
            config.download,
            cookies_path=cookies_path,
            ytmusic_client=client,
        )
        self._composer = composer or PlaylistArtifactsService(
            ascii_filenames=config.download.ascii_filenames,
            playlists_dir=config.playlists_dir,
            smart_playlists=config.smart_playlists,
        )
        self._replaygain = replaygain or ReplayGainService()
        self._cache = ExtractionCache(config.cache_path) if config.cache_path else None

        # Store last result for retrieval after iteration
        self._last_result: PlaylistDownloadResult | None = None

    # ============================================================================
    # PUBLIC API - Main entry points for playlist downloads
    # ============================================================================

    def download_playlist(
        self,
        url: str,
        cancel_token: CancelToken | None = None,
        *,
        retry_ids: list[str] | None = None,
        before_library_write: Callable[[], None] | None = None,
    ) -> Iterator[PlaylistProgress]:
        """Execute complete playlist download pipeline with progress updates.

        This is the main orchestration method that runs all four phases
        sequentially while yielding progress updates. Each phase checks for
        cancellation before starting, allowing graceful cancellation between
        phases rather than mid-operation.

        Why yield progress: Long-running downloads (hundreds of tracks) need
        real-time feedback for CLI progress bars, web UI updates, or logging.
        Progress updates are yielded after each track extraction/download and
        at composition milestones.

        Pipeline phases:
        1. "extracting" - Fetch track metadata from YouTube Music API
        2. "downloading" - Download audio files via yt-dlp (respects skip logic)
        3. "normalizing" - Apply ReplayGain tags (optional, if enabled)
        4. "composing" - Save cover art and publish playlists

        Args:
            url: YouTube Music playlist URL.
            cancel_token: Optional token for cancellation support. Checked
                before each phase starts (not during individual operations).
            retry_ids: Limit network downloads to these video IDs, reusing
                existing audio for the other entries in playlist order.
            before_library_write: Called once before any track can write files.

        Yields:
            PlaylistProgress with phase indicator, counts, and phase-specific
            data (extract_progress or download_progress).

        Raises:
            CancellationError: If cancel_token.is_cancelled becomes True.
            PlaylistParseError: If URL is invalid.
            PlaylistNotFoundError: If playlist doesn't exist.
            UpstreamAPIError: If API requests fail.

        Example:
            >>> for progress in service.download_playlist(url):
            ...     if progress.phase == "extracting":
            ...         print(f"Extracting: {progress.current}/{progress.total}")
            ...     elif progress.phase == "downloading":
            ...         result = progress.download_progress.result
            ...         print(f"Downloaded: {result.track.title}")
        """
        # Check for cancellation before starting
        self._last_result = None
        self._check_cancellation(cancel_token)

        # Log pipeline start
        logger.info(
            "Starting new download",
            extra={"header": "New Download"},
        )
        logger.info("URL: %s", url)

        cache_ctx = self._cache if self._cache is not None else nullcontext()
        with cache_ctx:
            # Phase 1: Extract metadata (all URL types: track, album, playlist)
            extracted_tracks: list[TrackMetadata] = []
            playlist_info: PlaylistInfo | None = None
            expected_count = 0
            playlist_total = 0

            for progress, extract_progress in self._extract_phase(url, cancel_token):
                if extract_progress.track is not None:
                    extracted_tracks.append(extract_progress.track)
                    if self._cache is not None:
                        self._cache.add(extract_progress.track)
                playlist_info = extract_progress.playlist_info
                playlist_total = extract_progress.playlist_total
                # The limit and UGC opt-out are intentional filters.
                expected_count = extract_progress.total - (
                    extract_progress.skipped_by_reason.get(SkipReason.UGC, 0)
                )
                yield progress

            # Early exit if no tracks found
            if not playlist_info:
                logger.warning("No tracks extracted, nothing to download")
                self._last_result = None
                return

            # Phase 2: Download tracks to disk
            download_results: list[DownloadResult] = []
            if extracted_tracks and before_library_write:
                self._check_cancellation(cancel_token)
                before_library_write()

            for progress, result in self._download_phase(
                extracted_tracks, cancel_token, retry_ids
            ):
                download_results.append(result)
                yield progress

            # Log download statistics
            self._log_download_stats(download_results)

            # A scanner may import the playlist as soon as the M3U appears.
            normalized: set[Path] = set()
            if self._config.apply_replaygain:
                normalized = yield from self._normalize_phase(
                    playlist_info,
                    download_results,
                    expected_count=playlist_total,
                    cancel_token=cancel_token,
                )

            # Phase 4: Publish playlist artifacts
            artifacts = ArtifactPaths()

            for progress, phase_artifacts in self._compose_phase(
                playlist_info,
                download_results,
                cancel_token,
                partial=len(download_results) < expected_count,
            ):
                artifacts = phase_artifacts
                yield progress

            if not extracted_tracks and not artifacts.preserved:
                logger.warning("No tracks extracted, nothing to download")
                return

            # Store complete result for retrieval via get_result()
            self._last_result = self._build_final_result(
                playlist_info, download_results, artifacts, normalized
            )

            self._log_failed_downloads(download_results)

            kind = playlist_info.kind.value.capitalize()
            logger.info("%s download complete", kind, extra={"status": "success"})

    def download_playlist_all(
        self,
        url: str,
        cancel_token: CancelToken | None = None,
        *,
        retry_ids: list[str] | None = None,
    ) -> PlaylistDownloadResult:
        """Execute complete playlist download and return final result.

        Convenience wrapper around download_playlist() that consumes all progress
        updates silently and returns only the final result. Use this when you
        don't need incremental progress updates (e.g., in tests, scripts, or
        simple CLI tools without progress bars).

        Why use this: Simpler API for cases where you just want the result
        without handling progress updates. Equivalent to consuming the
        download_playlist() iterator and calling get_result().

        Args:
            url: YouTube Music playlist URL.
            cancel_token: Optional token for cancellation support.

        Returns:
            Complete playlist download result with all download outcomes
            and generated artifact paths.

        Raises:
            ValueError: If the download yields no result (empty playlist).
            CancellationError: If cancel_token.is_cancelled becomes True.
            PlaylistParseError: If URL is invalid.
            PlaylistNotFoundError: If playlist doesn't exist.
            UpstreamAPIError: If API requests fail.

        Example:
            >>> result = service.download_playlist_all(url)
            >>> print(f"Downloaded {result.success_count} tracks")
            >>> print(f"M3U saved to: {result.m3u_path}")
        """
        # Consume iterator
        for _ in self.download_playlist(url, cancel_token, retry_ids=retry_ids):
            pass

        if self._last_result is None:
            raise ValueError("No tracks found in playlist")

        return self._last_result

    def get_result(self) -> PlaylistDownloadResult | None:
        """Retrieve the result of the most recent download operation.

        Why this exists: Allows callers to retrieve the final result after
        consuming the download_playlist() iterator. This is the recommended
        pattern for progress-driven downloads:
        1. Iterate through download_playlist() for progress updates
        2. Call get_result() to get the complete result object

        Returns:
            The last download result with all outcomes and artifact paths,
            or None if no download has completed yet.
        """
        return self._last_result

    # ============================================================================
    # CANCELLATION SUPPORT - Check and handle cancellation requests
    # ============================================================================

    def _check_cancellation(self, cancel_token: CancelToken | None) -> None:
        """Check if operation has been cancelled and raise exception if so.

        Args:
            cancel_token: Optional cancellation token to check.

        Raises:
            CancellationError: If cancel_token.is_cancelled is True.
        """
        if cancel_token and cancel_token.is_cancelled:
            raise CancellationError("Operation cancelled")

    # ============================================================================
    # PHASE 1: EXTRACTION - Fetch track metadata from YouTube Music
    # ============================================================================

    def _extract_phase(
        self,
        url: str,
        cancel_token: CancelToken | None,
    ) -> Iterator[tuple[PlaylistProgress, ExtractProgress]]:
        """Execute metadata extraction phase with progress updates.

        Fetches track metadata from the YouTube Music URL. Handles all URL types
        (single track, album, playlist). Yields (progress, extract_progress)
        tuples so the caller can collect tracks and playlist info.

        Args:
            url: YouTube Music URL (single track, album, or playlist).
            cancel_token: Optional cancellation token.

        Yields:
            Tuples of (PlaylistProgress, ExtractProgress). The caller collects
            tracks from extract_progress.track and playlist_info.
        """
        logger.info(
            "Fetching metadata",
            extra={"phase": "extracting", "phase_num": 1},
        )

        for progress in self._extractor.extract(
            url,
            max_items=self._config.max_items,
            cancel_token=cancel_token,
            cache=self._cache,
        ):
            yield (
                PlaylistProgress(
                    phase="extracting",
                    current=progress.current,
                    total=progress.total,
                    extract_progress=progress,
                ),
                progress,
            )

    # ============================================================================
    # PHASE 2: DOWNLOAD - Download tracks to disk via yt-dlp
    # ============================================================================

    def _download_phase(
        self,
        tracks: list[TrackMetadata],
        cancel_token: CancelToken | None,
        retry_ids: list[str] | None,
    ) -> Iterator[tuple[PlaylistProgress, DownloadResult]]:
        """Execute track download phase with progress updates.

        Downloads all tracks to disk using yt-dlp. Yields (progress, result)
        tuples so the caller can collect download results.

        Args:
            tracks: List of track metadata to download.
            cancel_token: Optional cancellation token (checked by DownloadService).

        Yields:
            Tuples of (PlaylistProgress, DownloadResult). The caller collects
            results into a local list.
        """
        self._check_cancellation(cancel_token)

        logger.info(
            "Downloading %d tracks",
            len(tracks),
            extra={"phase": "downloading", "phase_num": 2},
        )

        downloads = (
            self._downloader.download_tracks(tracks, cancel_token)
            if retry_ids is None
            else self._downloader.download_tracks(
                tracks, cancel_token, retry_ids=set(retry_ids)
            )
        )
        for progress in downloads:
            yield (
                PlaylistProgress(
                    phase="downloading",
                    current=progress.current,
                    total=progress.total,
                    download_progress=progress,
                ),
                progress.result,
            )

    def _log_download_stats(self, results: list[DownloadResult]) -> None:
        """Log download statistics after download phase completes."""
        success_count = sum(1 for r in results if r.status == DownloadStatus.SUCCESS)
        failed_count = sum(1 for r in results if r.status == DownloadStatus.FAILED)
        skipped_by_reason = aggregate_skip_reasons(results)

        logger.info(
            "Downloads complete",
            extra={
                "stats": {
                    "stats_type": "download",
                    "success": success_count,
                    "failed": failed_count,
                    "skipped_by_reason": {
                        k.value: v for k, v in skipped_by_reason.items()
                    },
                }
            },
        )

    def _log_failed_downloads(self, results: list[DownloadResult]) -> None:
        """Log failed downloads at the end."""
        failed = [r for r in results if r.status == DownloadStatus.FAILED]
        if not failed:
            return

        track_word = "track" if len(failed) == 1 else "tracks"
        header = f"Failed Downloads ({len(failed)} {track_word})"
        logger.warning(header, extra={"header": header})

        for result in failed:
            logger.warning(
                "%s - %s: %s",
                result.track.artist,
                result.track.title,
                result.error or "unknown error",
                extra={
                    "status": "failed",
                    "track_title": result.track.title,
                    "track_artist": result.track.artist,
                },
            )

    # ============================================================================
    # PHASE 4: COMPOSITION - Generate M3U playlists and save cover art
    # ============================================================================

    def _compose_phase(
        self,
        playlist_info: PlaylistInfo,
        results: list[DownloadResult],
        cancel_token: CancelToken | None,
        *,
        partial: bool,
    ) -> Iterator[tuple[PlaylistProgress, ArtifactPaths]]:
        """Execute playlist composition phase with progress updates.

        Generates M3U playlist files and saves cover art to disk. Yields
        (progress, ArtifactPaths) tuples so the caller can collect
        the artifact paths.

        Args:
            playlist_info: Playlist metadata for file generation.
            results: Download results to include in M3U files.
            cancel_token: Optional cancellation token.

        Yields:
            Tuples of (PlaylistProgress, ArtifactPaths).
        """
        self._check_cancellation(cancel_token)

        # Determine what we're actually generating
        is_album = playlist_info.kind == ContentKind.ALBUM
        is_track = playlist_info.kind == ContentKind.TRACK
        will_generate_m3u = self._config.generate_m3u and not (
            is_track or (self._config.skip_album_m3u and is_album)
        )
        will_save_cover = self._config.save_cover and not is_track

        # Build phase message based on what we're doing
        if will_generate_m3u or will_save_cover:
            actions = []
            if will_generate_m3u:
                actions.append("playlist file")
            if will_save_cover:
                actions.append("cover")
            message = f"Saving {' and '.join(actions)}"
        elif is_track:
            message = "Single track, no artifacts"
        else:
            message = "No artifacts to generate"

        logger.info(message, extra={"phase": "composing", "phase_num": 4})

        yield (
            PlaylistProgress(
                phase="composing",
                current=0,
                total=1,
                message=message,
            ),
            ArtifactPaths(),
        )

        self._check_cancellation(cancel_token)
        artifact_paths = self._composer.compose(
            self._config.download.base_path,
            playlist_info,
            results,
            generate_m3u=self._config.generate_m3u,
            save_cover=self._config.save_cover,
            skip_album_m3u=self._config.skip_album_m3u,
            partial=partial,
        )

        yield (
            PlaylistProgress(
                phase="composing",
                current=1,
                total=1,
                message="Done",
            ),
            artifact_paths,
        )

    # ============================================================================
    # PHASE 3: NORMALIZATION - Apply ReplayGain tags using rsgain
    # ============================================================================

    def _normalize_phase(
        self,
        playlist_info: PlaylistInfo,
        results: list[DownloadResult],
        *,
        expected_count: int,
        cancel_token: CancelToken | None,
    ) -> Generator[PlaylistProgress, None, set[Path]]:
        """Execute ReplayGain normalization phase with progress updates.

        Applies ReplayGain/R128 tags to successfully downloaded tracks using
        rsgain. For complete album downloads, calculates both album and track
        gain. For partial downloads or playlists, only calculates track gain.

        This phase is optional and only runs if apply_replaygain is enabled.
        All errors are non-fatal - the pipeline continues even if rsgain fails.

        Args:
            playlist_info: Playlist metadata for determining album mode.
            results: Download results to identify successful downloads.
            expected_count: Number of tracks expected (for album completeness check).
            cancel_token: Optional cancellation token.

        Yields:
            PlaylistProgress with phase="normalizing" and status messages.
        """
        self._check_cancellation(cancel_token)

        # Collect successfully downloaded files
        root = self._config.download.base_path.resolve()
        downloaded_files = [
            r.output_path
            for r in results
            if r.status == DownloadStatus.SUCCESS
            and r.output_path
            and is_library_track(r.output_path, root)
        ]

        if not downloaded_files:
            logger.debug("No files to normalize")
            return set()

        # A resumed album can include verified tracks from an earlier run.
        # Never rewrite unrelated files just because their names collided.
        album_files = [
            r.output_path
            for r in results
            if r.output_path
            and is_library_track(r.output_path, root)
            and r.output_path.is_file()
            and (
                r.status == DownloadStatus.SUCCESS
                or (r.status == DownloadStatus.SKIPPED and r.verified)
            )
        ]
        is_complete_album = (
            playlist_info.kind == ContentKind.ALBUM
            and not playlist_info.unavailable_tracks
            and len(set(album_files)) == len(results) == expected_count
            and all(r.track.total_tracks in (None, expected_count) for r in results)
        )
        if is_complete_album:
            downloaded_files = album_files

        mode_desc = "album + track gain" if is_complete_album else "track gain only"
        logger.info(
            "Applying ReplayGain (%s) to %d file(s)",
            mode_desc,
            len(downloaded_files),
            extra={"phase": "normalizing", "phase_num": 3},
        )

        yield PlaylistProgress(
            phase="normalizing",
            current=0,
            total=1,
            message=f"Applying ReplayGain ({mode_desc})...",
        )

        self._check_cancellation(cancel_token)
        success = self._replaygain.apply_replaygain(
            downloaded_files,
            self._config.download.codec,
            album_mode=is_complete_album,
        )

        if success:
            yield PlaylistProgress(
                phase="normalizing",
                current=1,
                total=1,
                message="ReplayGain applied",
            )
            return set(downloaded_files)
        else:
            # Non-fatal: warn but continue
            yield PlaylistProgress(
                phase="normalizing",
                current=1,
                total=1,
                message="ReplayGain skipped (rsgain unavailable or failed)",
            )
            return set()

    # ============================================================================
    # RESULT CONSTRUCTION - Build final result object
    # ============================================================================

    def _build_final_result(
        self,
        playlist_info: PlaylistInfo,
        results: list[DownloadResult],
        artifacts: ArtifactPaths,
        normalized: set[Path],
    ) -> PlaylistDownloadResult:
        """Construct final result object with all download outcomes.

        Args:
            playlist_info: Metadata about the playlist.
            results: All download results from phase 2.
            artifacts: Paths to generated playlist artifacts.

        Returns:
            Complete playlist download result.
        """
        root = self._config.download.base_path
        title, entries = published_playlist(root, artifacts.m3u)
        changed = set(artifacts.changed) | normalized
        for result in results:
            if result.output_path and (
                result.status == DownloadStatus.SUCCESS
                or result.lyrics_written
                or result.covers_written
            ):
                changed.add(result.output_path)
        directories = {
            path.parent.relative_to(root).as_posix()
            for path in changed
            if path.is_relative_to(root)
        }
        changes = LibraryChanges(
            audio=sum(r.status == DownloadStatus.SUCCESS for r in results),
            playlists=sum(p.suffix in {".m3u", ".nsp"} for p in artifacts.changed),
            covers=sum(p.suffix == ".jpg" for p in artifacts.changed)
            + sum(r.covers_written for r in results),
            lyrics=sum(r.lyrics_written for r in results),
            metadata=len(normalized),
        )
        return PlaylistDownloadResult(
            playlist_info=playlist_info,
            download_results=results,
            m3u_path=artifacts.m3u,
            cover_path=artifacts.cover,
            library_changes=changes,
            changed_directories=sorted(directories),
            playlist_preserved=artifacts.preserved,
            partial=artifacts.partial
            or any(
                r.status == DownloadStatus.FAILED or not r.output_path for r in results
            ),
            retryable_ids=list(
                dict.fromkeys(r.track.video_id for r in results if r.retryable)
            ),
            playlist_name=title,
            playlist_tracks=entries,
        )
