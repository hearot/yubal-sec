"""Download service for YouTube Music tracks using yt-dlp."""

import glob
import logging
import os
import shutil
import tempfile
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any, Protocol

import yt_dlp
from mediafile import MediaFile
from yt_dlp.utils import DownloadCancelled

from yubal.client import YTMusicProtocol
from yubal.config import DownloadConfig
from yubal.exceptions import CancellationError, DownloadError
from yubal.models.cancel import CancelToken
from yubal.models.enums import DownloadStatus, MatchResult, SkipReason
from yubal.models.progress import DownloadProgress
from yubal.models.results import DownloadResult
from yubal.models.track import TrackMetadata
from yubal.services.library_index import LibraryIndex
from yubal.services.lyrics import (
    LrclibFetcher,
    LyricsFetcher,
    LyricsService,
    LyricsServiceProtocol,
    YouTubeMusicLyricsFetcher,
)
from yubal.services.tagging_service import AudioFileTaggingService
from yubal.utils.atomic import publish_new_file, write_if_changed
from yubal.utils.cover import fetch_cover
from yubal.utils.filename import (
    build_track_path,
    build_unmatched_track_path,
    build_unofficial_track_path,
)

logger = logging.getLogger(__name__)


# ============================================================================
# PROTOCOL & CONSTANTS
# ============================================================================


class DownloaderProtocol(Protocol):
    """Protocol for download backends.

    This protocol enables dependency injection and testing.
    Implement this protocol to create mock downloaders for testing.
    """

    def download(
        self,
        video_id: str,
        output_path: Path,
        cancel_token: CancelToken | None = None,
    ) -> Path:
        """Download a track to the specified path.

        Returns:
            Actual path where file was saved (with extension).
        """
        ...


# ============================================================================
# YT-DLP BACKEND - Low-level downloader using yt-dlp library
# ============================================================================


def _use_output_path_as_is(ydl: Any) -> None:
    """Stop yt-dlp from expanding ``$VAR`` and ``~`` in the output path.

    yt-dlp treats its output template like a shell would. Ours is a finished
    path built from the names YouTube gives: an album called "$HOME" must be
    a folder with that name, and no variable of the environment may end up in
    a file name. yt-dlp has no option for this; test_robustness.py checks,
    against the real yt-dlp, that this still works.
    """
    ydl._outtmpl_expandpath = lambda outtmpl: outtmpl


class YTDLPDownloader:
    """yt-dlp based downloader for YouTube Music tracks.

    Wraps yt-dlp with consistent configuration and error handling.
    Implements DownloaderProtocol for dependency injection and testing.

    The downloader handles:
    - Audio extraction with FFmpeg post-processing
    - Output path management (creates directories as needed)
    - Capture of actual output path (which may differ from template)
    """

    YOUTUBE_MUSIC_URL = "https://music.youtube.com/watch?v={video_id}"
    MAX_RETRIES: int = 3
    RETRY_BASE_DELAY: float = 1.0  # seconds, doubles each retry (1s, 2s, 4s)

    def __init__(
        self,
        config: DownloadConfig,
        cookies_path: Path | None = None,
    ) -> None:
        """Initialize the downloader.

        Args:
            config: Download configuration (codec, quality, output paths).
            cookies_path: Optional path to cookies.txt for authentication.
                         Required for age-restricted or premium content.
        """
        self._config = config
        self._cookies_path = cookies_path

        if cookies_path and cookies_path.exists():
            logger.info("Using cookies for yt-dlp downloads")
        else:
            logger.info("No cookies configured for yt-dlp downloads")

    def _build_yt_dlp_options(
        self, output_path: Path, cookies_override: Path | None = None
    ) -> dict[str, Any]:
        """Build yt-dlp options for audio extraction and post-processing.

        Why these options: Configures yt-dlp to download best audio quality and
        convert to the target codec (e.g., MP3, M4A) using FFmpeg. The quiet
        flags control console output verbosity.

        Args:
            output_path: Target path for the downloaded file.
            cookies_override: Optional path to a temp cookies copy. When provided,
                this is used instead of the original cookies path to prevent yt-dlp
                from overwriting the original file.

        Returns:
            Dictionary of yt-dlp options.
        """
        codec = self._config.codec.value
        opts: dict[str, Any] = {
            "format": (
                f"bestaudio[ext={codec}]/bestaudio[acodec={codec}]/bestaudio/best"
            ),
            # The path is final: "%" must not be read as a template field
            # ("50%(id)s off" would get the video ID in the middle).
            "outtmpl": str(output_path).replace("%", "%%"),
            "color": "never",  # Disable ANSI codes in error messages
            "postprocessors": [
                {
                    "key": "FFmpegExtractAudio",
                    "preferredcodec": self._config.codec.value,
                    "preferredquality": str(self._config.quality),
                }
            ],
            "quiet": self._config.quiet,
            "no_warnings": self._config.quiet,
            "noprogress": self._config.quiet,
            # Rate limiting mitigation: exponential backoff (1s, 2s, 4s, 8s, ...)
            "retry_sleep_functions": {
                "http": lambda n: min(2**n, 30),  # Cap at 30s
                "fragment": lambda n: min(2**n, 30),
            },
            # Fetch the EJS challenge solver. See issue #29 https://github.com/guillevc/yubal/issues/29
            "remote_components": ["ejs:github"],
        }

        # Use cookies for age-restricted content, premium quality, etc.
        cookies = cookies_override or self._cookies_path
        if cookies and cookies.exists():
            opts["cookiefile"] = str(cookies)

        return opts

    def _is_retryable_error(self, error_msg: str) -> bool:
        """Check if the error is a retryable transient HTTP error."""
        retryable_patterns = (
            "HTTP Error 403",
            "403 Forbidden",
            "HTTP Error 429",
            "HTTP Error 5",  # Catches 500, 502, 503, etc.
        )
        return any(pattern in error_msg for pattern in retryable_patterns)

    def _cleanup_partial_downloads(self, output_path: Path) -> None:
        """Remove partial download files before retry."""
        # The name is not a pattern: "[" and "]" are in every unmatched track
        pattern = f"{glob.escape(output_path.name)}*.part"
        for partial in output_path.parent.glob(pattern):
            partial.unlink(missing_ok=True)

    def _cleanup_cancelled_download(self, output_path: Path) -> None:
        """Remove what a cancelled download left behind.

        A download cancelled while FFmpeg runs leaves the converted file in
        place, complete but without tags: the next sync would find it, take
        the track for downloaded and never tag it.
        """
        self._cleanup_partial_downloads(output_path)
        for leftover in (
            output_path,
            Path(f"{output_path}.{self._config.codec.value}"),
        ):
            try:
                if leftover.is_file():
                    leftover.unlink()
            except OSError:
                logger.debug("Could not remove %s", leftover, exc_info=True)

    def download(
        self,
        video_id: str,
        output_path: Path,
        cancel_token: CancelToken | None = None,
    ) -> Path:
        """Download a track and extract audio to the specified path.

        Why hook-based path capture: yt-dlp may change the output filename during
        post-processing (e.g., adding codec extension). We use a postprocessor hook
        to capture the actual output path after FFmpeg completes.

        Error handling: Provides specific error messages for common issues like
        region-locked videos or authentication requirements, making debugging easier.

        Args:
            video_id: YouTube video ID.
            output_path: Target path for the downloaded file (without extension).
            cancel_token: Optional token for cancellation support.

        Returns:
            Actual path where file was saved (with extension).

        Raises:
            DownloadError: If download fails.
            CancellationError: If cancel_token is cancelled during download.
        """
        output_path.parent.mkdir(parents=True, exist_ok=True)

        # Copy cookies to temp file to prevent yt-dlp from modifying the original.
        # yt-dlp writes back its cookie jar to cookiefile, stripping entries
        # needed by ytmusicapi (SID, HSID, SSID).
        temp_cookies: Path | None = None
        if self._cookies_path and self._cookies_path.exists():
            fd, tmp = tempfile.mkstemp(suffix=".txt", prefix="yubal_cookies_")
            os.close(fd)
            temp_cookies = Path(tmp)
            # The content only: mkstemp made the file private (0600), and the
            # mode of the original must not replace that.
            shutil.copyfile(self._cookies_path, temp_cookies)

        try:
            opts = self._build_yt_dlp_options(output_path, temp_cookies)
            url = self.YOUTUBE_MUSIC_URL.format(video_id=video_id)

            logger.debug("Downloading %s to %s", video_id, output_path)

            actual_path: Path | None = None

            def capture_postprocessed_path(d: dict[str, Any]) -> None:
                """Capture the final output path after FFmpeg post-processing."""
                nonlocal actual_path
                # Capture filepath after FFmpeg postprocessor completes
                if d["status"] == "finished":
                    filepath = d.get("info_dict", {}).get("filepath")
                    if filepath:
                        actual_path = Path(filepath)

            def _cancel_hook(d: dict[str, Any]) -> None:
                if cancel_token and cancel_token.is_cancelled:
                    raise DownloadCancelled("Download cancelled")

            opts["progress_hooks"] = [_cancel_hook]
            opts["postprocessor_hooks"] = [
                capture_postprocessed_path,
                _cancel_hook,
            ]

            for attempt in range(self.MAX_RETRIES + 1):
                try:
                    with yt_dlp.YoutubeDL(opts) as ydl:
                        _use_output_path_as_is(ydl)
                        ydl.download([url])
                    break  # Success
                except DownloadCancelled as e:
                    self._cleanup_cancelled_download(output_path)
                    raise CancellationError("Download cancelled") from e
                except (KeyboardInterrupt, SystemExit):
                    raise
                except Exception as e:
                    error_msg = str(e)

                    # Non-retryable errors - fail immediately
                    if "Video unavailable" in error_msg:
                        logger.error(
                            "Video %s is unavailable (may be region-locked)",
                            video_id,
                        )
                        raise DownloadError(
                            f"Video {video_id} is unavailable "
                            "(may be region-locked or removed)"
                        ) from e
                    if "Sign in" in error_msg or "cookies" in error_msg.lower():
                        logger.error("Authentication required for video %s", video_id)
                        raise DownloadError(
                            f"Authentication required for {video_id}. "
                            "Try providing a cookies.txt file."
                        ) from e

                    # Retryable transient errors (403, 429, 5xx)
                    if self._is_retryable_error(error_msg):
                        if attempt < self.MAX_RETRIES:
                            delay = self.RETRY_BASE_DELAY * (2**attempt)
                            logger.warning(
                                "Transient error downloading %s (attempt %d/%d), "
                                "retrying in %.1fs: %s",
                                video_id,
                                attempt + 1,
                                self.MAX_RETRIES + 1,
                                delay,
                                error_msg,
                            )
                            self._cleanup_partial_downloads(output_path)
                            time.sleep(delay)
                            continue
                        # All retries exhausted
                        logger.error(
                            "Failed to download %s after %d attempts: %s",
                            video_id,
                            self.MAX_RETRIES + 1,
                            error_msg,
                        )
                        raise DownloadError(
                            f"Failed to download {video_id} after "
                            f"{self.MAX_RETRIES + 1} attempts: {e}"
                        ) from e

                    # Other errors - fail immediately
                    logger.exception("Failed to download %s: %s", video_id, e)
                    raise DownloadError(f"Failed to download {video_id}: {e}") from e
        finally:
            if temp_cookies is not None:
                temp_cookies.unlink(missing_ok=True)

        # Return actual path captured by hook, or fallback to expected path
        return self._resolve_output_path(actual_path, output_path)

    def _resolve_output_path(
        self, captured_path: Path | None, expected_path: Path
    ) -> Path:
        """Resolve the final output path after download.

        Why fallback logic: If the hook didn't capture the path (edge cases,
        yt-dlp internals changed), we construct the expected path by adding
        the codec extension.

        Args:
            captured_path: Path captured by postprocessor hook (may be None).
            expected_path: Expected output path without extension.

        Returns:
            Final output path with extension.
        """
        # Use captured path if available and exists
        if captured_path and captured_path.exists():
            return captured_path

        # Fallback to expected path with codec extension
        # (use string concat - with_suffix breaks on dots in filename)
        expected_with_ext = Path(f"{expected_path}.{self._config.codec.value}")
        if expected_with_ext.exists():
            return expected_with_ext

        return expected_path


# ============================================================================
# DOWNLOAD SERVICE - High-level orchestration for track downloads
# ============================================================================


class DownloadService:
    """Service for downloading YouTube Music tracks.

    Pipeline Overview:
    ==================
    1. download_tracks() - Main entry point: iterates through tracks,
                          yields progress updates as downloads complete
    2. download_track() - Downloads single track: checks if exists,
                         selects video ID, downloads, tags with metadata
    3. _select_video_id_for_download() - Chooses ATV or OMV video ID
                         based on availability (prefers ATV for audio quality)
    4. _build_output_path_for_track() - Constructs file path using artist,
                         album, and track metadata
    5. _apply_metadata_tags() - Tags downloaded file with ID3/MP4 tags
                         and embeds cover art

    Example:
        >>> from yubal.config import DownloadConfig
        >>> config = DownloadConfig(base_path=Path("./music"))
        >>> service = DownloadService(config)
        >>> result = service.download_track(track_metadata)
        >>> if result.status == DownloadStatus.SUCCESS:
        ...     print(f"Downloaded to: {result.output_path}")
    """

    def __init__(
        self,
        config: DownloadConfig,
        downloader: DownloaderProtocol | None = None,
        cookies_path: Path | None = None,
        lyrics_service: LyricsServiceProtocol | None = None,
        ytmusic_client: YTMusicProtocol | None = None,
    ) -> None:
        """Initialize the service.

        Args:
            config: Download configuration.
            downloader: Optional downloader implementation.
                        Uses YTDLPDownloader if not provided.
            cookies_path: Optional path to cookies.txt for authentication.
                         Required for age-restricted or premium content.
            lyrics_service: Optional lyrics service implementation.
                           Uses LyricsService if fetch_lyrics is enabled.
            ytmusic_client: Optional YTMusic client used to enable the
                           YouTube Music lyrics fallback chain. When provided
                           and `config.ytmusic_lyrics_fallback` is True, the
                           composite tries lrclib first and falls back to
                           YouTube Music's lyrics.
        """
        self._config = config
        self._downloader = downloader or YTDLPDownloader(config, cookies_path)
        self._index = (
            LibraryIndex(config.index_path, config.base_path)
            if config.index_path
            else None
        )
        self._tagger = AudioFileTaggingService()
        self._lyrics_service: LyricsServiceProtocol | None = (
            lyrics_service
            if lyrics_service is not None
            else self._build_lyrics_service(config, ytmusic_client)
        )

    @staticmethod
    def _build_lyrics_service(
        config: DownloadConfig,
        ytmusic_client: YTMusicProtocol | None,
    ) -> LyricsServiceProtocol | None:
        """Construct the default composite lyrics service.

        Returns None when lyrics fetching is disabled. Always includes the
        lrclib fetcher; appends the YouTube Music fetcher when a client is
        available and `ytmusic_lyrics_fallback` is enabled.
        """
        if not config.fetch_lyrics:
            return None

        fetchers: list[LyricsFetcher] = [LrclibFetcher()]
        if config.ytmusic_lyrics_fallback and ytmusic_client is not None:
            fetchers.append(YouTubeMusicLyricsFetcher(ytmusic_client))
        return LyricsService(fetchers=fetchers)

    # ============================================================================
    # PUBLIC API - Main entry points for downloading tracks
    # ============================================================================

    def download_tracks(
        self,
        tracks: list[TrackMetadata],
        cancel_token: CancelToken | None = None,
        *,
        retry_ids: set[str] | None = None,
    ) -> Iterator[DownloadProgress]:
        """Download multiple tracks with progress updates.

        Yields progress updates as each track is downloaded, making this ideal
        for CLI progress bars or UI updates. Supports cancellation via token.

        Why yield progress: Allows callers to display real-time feedback during
        long-running downloads (some playlists have hundreds of tracks).

        Args:
            tracks: List of track metadata to download.
            cancel_token: Optional token for cancellation support.

        Yields:
            DownloadProgress with current/total counts and the download result.

        Raises:
            CancellationError: If cancel_token.is_cancelled becomes True.

        Example:
            >>> for progress in downloader.download_tracks(tracks):
            ...     print(f"[{progress.current}/{progress.total}]")
        """
        total = len(tracks)

        for i, track in enumerate(tracks):
            # Check for cancellation before each download
            if cancel_token and cancel_token.is_cancelled:
                raise CancellationError("Download cancelled")

            logger.info(
                "%s - %s",
                track.artist,
                track.title,
                extra={
                    "event_type": "track_download",
                    "current": i + 1,
                    "total": total,
                    "track_title": track.title,
                    "track_artist": track.artist,
                },
            )

            result = self.download_track(
                track,
                cancel_token=cancel_token,
                reuse_only=retry_ids is not None and track.video_id not in retry_ids,
            )
            yield DownloadProgress(current=i + 1, total=total, result=result)

    def download_track(
        self,
        track: TrackMetadata,
        cancel_token: CancelToken | None = None,
        *,
        reuse_only: bool = False,
    ) -> DownloadResult:
        """Download a single track with metadata tagging.

        Download pipeline:
        1. Build output path from track metadata
        2. Skip if file already exists (no overwrite)
        3. Select video ID (prefer ATV for audio quality)
        4. Download audio using yt-dlp
        5. Apply metadata tags (ID3/MP4) and embed cover art

        Why skip existing: Prevents re-downloading tracks if the download is
        interrupted and resumed. Users can manually delete files to re-download.

        Args:
            track: Track metadata.

        Returns:
            DownloadResult with status, path, and any error information.
        """
        output_path = self._build_output_path_for_track(track)

        try:
            video_id = self._select_video_id_for_download(track)
        except DownloadError as e:
            logger.error("Track '%s' failed: %s", track.title, e)
            return DownloadResult(
                track=track,
                status=DownloadStatus.FAILED,
                error=str(e),
            )

        # Skip existing files (with_suffix breaks on dots in filename)
        expected = Path(f"{output_path}.{self._config.codec.value}")
        indexed = (
            self._index.lookup(video_id, self._config.codec.value)
            if self._index
            else None
        )
        inspection = None
        if indexed:
            if indexed.unchanged:
                inspection = (indexed.verified, indexed.cover)
                expected = indexed.path
            else:
                # ReplayGain and user edits can both change a file between runs.
                verified, cover = self._inspect(indexed.path, track)
                if verified:
                    expected = indexed.path
                    inspection = verified, cover
        try:
            if expected.is_symlink() or not expected.resolve().is_relative_to(
                self._config.base_path.resolve()
            ):
                raise ValueError("Unsafe output path")
        except (OSError, ValueError, RuntimeError):
            return DownloadResult(
                track=track,
                status=DownloadStatus.FAILED,
                error="Unsafe output path",
                video_id_used=video_id,
            )
        if expected.is_file():
            logger.info(
                "Skipped (%s): '%s'",
                SkipReason.FILE_EXISTS.label,
                expected,
                extra={"status": "skipped", "file_path": str(expected)},
            )
            # Still fetch lyrics for existing files that don't have them yet
            verified, has_cover = inspection or self._inspect(expected, track)
            written = 0 if reuse_only else self._fetch_and_save_lyrics(expected, track)
            if self._index and (not indexed or not indexed.unchanged or written):
                self._index.record(
                    track,
                    expected,
                    verified=verified,
                    cover=has_cover,
                    downloaded=bool(indexed and indexed.unchanged),
                )
            return DownloadResult(
                track=track,
                status=DownloadStatus.SKIPPED,
                output_path=expected,
                video_id_used=video_id,
                skip_reason=SkipReason.FILE_EXISTS,
                verified=verified,
                lyrics_written=written,
            )

        if reuse_only:
            return DownloadResult(
                track=track,
                status=DownloadStatus.SKIPPED,
                skip_reason=SkipReason.NOT_REQUESTED,
            )
        try:
            output_path.parent.mkdir(parents=True, exist_ok=True)
            with tempfile.TemporaryDirectory(
                prefix=".yubal-", dir=output_path.parent
            ) as stage:
                staged = self._downloader.download(
                    video_id, Path(stage) / output_path.name, cancel_token
                )
                tagged, cover = self._apply_metadata_tags(staged, track)
                if cancel_token and cancel_token.is_cancelled:
                    raise CancellationError("Download cancelled")
                publish_new_file(staged, expected)
            actual_path = expected
            written = self._fetch_and_save_lyrics(actual_path, track)
            if self._index:
                self._index.record(
                    track, actual_path, verified=tagged, cover=cover, downloaded=True
                )

            logger.info(
                "Downloaded: '%s'",
                actual_path,
                extra={"status": "success", "file_path": str(actual_path)},
            )

            return DownloadResult(
                track=track,
                status=DownloadStatus.SUCCESS,
                output_path=actual_path,
                video_id_used=video_id,
                verified=True,
                lyrics_written=written,
            )
        except DownloadError as e:
            logger.error("Track '%s' failed: %s", track.title, e)
            return DownloadResult(
                track=track,
                status=DownloadStatus.FAILED,
                error=str(e),
                video_id_used=video_id,
            )
        except CancellationError:
            raise
        except Exception as e:
            # Anything else (a full disk, a path the filesystem refuses...)
            # fails this track, not the tracks after it.
            logger.exception("Track '%s' failed: %s", track.title, e)
            return DownloadResult(
                track=track,
                status=DownloadStatus.FAILED,
                error=str(e) or type(e).__name__,
                video_id_used=video_id,
            )

    # ============================================================================
    # VIDEO ID SELECTION - Choose best video variant for download
    # ============================================================================

    def _select_video_id_for_download(self, track: TrackMetadata) -> str:
        """Select the best video ID for downloading the track.

        Video ID Selection Priority:
        1. ATV (Audio Track Video) - Album version, best audio quality
        2. OMV (Official Music Video) - Fallback, may have different audio mix

        Why prefer ATV: Audio Track Videos contain the canonical album version
        with best audio quality. OMVs may have different mixing, radio edits,
        or background noise from the video.

        Args:
            track: Track metadata containing video IDs.

        Returns:
            Video ID to download.

        Raises:
            DownloadError: If no video ID is available for the track.
        """
        video_id = track.video_id
        if not video_id:
            raise DownloadError(
                f"No video ID available for track: '{track.title}' by {track.artist}"
            )
        return video_id

    # ============================================================================
    # PATH CONSTRUCTION - Build output paths from track metadata
    # ============================================================================

    def _build_output_path_for_track(self, track: TrackMetadata) -> Path:
        """Build output path for a track using organized directory structure.

        Matched tracks use: base_path/Artist/YEAR - Album/NN - Title
        Unmatched tracks use: base_path/_Unmatched/Artist - Title [videoId]

        The extension is added by yt-dlp during post-processing.

        Args:
            track: Track metadata.

        Returns:
            Output path (without extension, yt-dlp adds it during download).
        """
        match track.match_result:
            case MatchResult.UNMATCHED:
                return build_unmatched_track_path(
                    base=self._config.base_path,
                    artist=track.primary_album_artist,
                    title=track.title,
                    video_id=track.video_id or "unknown",
                    ascii_filenames=self._config.ascii_filenames,
                )
            case MatchResult.UNOFFICIAL:
                return build_unofficial_track_path(
                    base=self._config.base_path,
                    artist=track.primary_album_artist,
                    title=track.title,
                    video_id=track.video_id or "unknown",
                    ascii_filenames=self._config.ascii_filenames,
                )
            case MatchResult.MATCHED:
                return build_track_path(
                    base=self._config.base_path,
                    artist=track.primary_album_artist,
                    year=track.year,
                    album=track.album,
                    track_number=track.track_number,
                    title=track.title,
                    ascii_filenames=self._config.ascii_filenames,
                )

    # ============================================================================
    # METADATA TAGGING - Embed ID3/MP4 tags and cover art
    # ============================================================================

    @staticmethod
    def _inspect(path: Path, track: TrackMetadata) -> tuple[bool, bool]:
        try:
            audio = MediaFile(path)
            identity = getattr(audio, "youtube_video_id", None)
            matches = (
                identity == track.video_id
                if identity
                else (
                    audio.title == track.title
                    and audio.album == track.album
                    and audio.track == track.track_number
                    and audio.albumartist == track.album_artist
                )
            )
            return bool(matches and audio.length > 0), bool(audio.art)
        except Exception:
            return False, False

    def _apply_metadata_tags(
        self, path: Path, track: TrackMetadata
    ) -> tuple[bool, bool]:
        """Apply ID3/MP4 metadata tags and embed cover art to audio file.

        Downloads the cover art from YouTube and embeds it along with all track
        metadata (title, artist, album, track number, year, etc.) into the audio
        file using the appropriate tagging format (ID3 for MP3, MP4 tags for M4A).

        Why non-fatal: Tagging failures shouldn't delete the successfully downloaded
        audio file. Users can manually tag files later if needed. Common failures
        include network issues fetching cover art or unsupported codec formats.

        Args:
            path: Path to the audio file.
            track: Track metadata.
        """
        try:
            cover = fetch_cover(track.cover_url)
            self._tagger.apply_metadata_tags(path, track, cover)
            return True, bool(cover)
        except Exception as e:
            logger.exception("Failed to tag %s: %s", path, e)
            return False, False

    # ============================================================================
    # LYRICS FETCHING - Fetch and save synced lyrics from lrclib.net
    # ============================================================================

    def _fetch_and_save_lyrics(self, path: Path, track: TrackMetadata) -> int:
        """Fetch lyrics from lrclib.net and save as .lrc file.

        Fetches synced lyrics using track title, primary artist, and duration.
        Saves lyrics as an LRC file alongside the audio file. Failures are
        logged at DEBUG level and do not affect the download status.

        Why non-fatal: Lyrics are a nice-to-have enhancement. Many tracks won't
        have lyrics available (instrumentals, obscure tracks), so failures are
        expected and should not cause warnings.

        Args:
            path: Path to the audio file.
            track: Track metadata (must have duration_seconds).
        """
        service = self._lyrics_service
        if not service or not track.duration_seconds:
            return 0
        lrc = path.with_suffix(".lrc")
        yaml_path = path.with_suffix(".yaml")
        want_words = self._config.word_synced_lyrics and not yaml_path.exists()
        if lrc.exists() and not want_words:
            return 0
        written = 0
        try:
            if isinstance(service, LyricsService):
                lyrics, words = service.lookup(
                    track.title,
                    track.artists[0],
                    track.duration_seconds,
                    track.video_id,
                    track.album,
                    want_words,
                )
            else:
                lyrics = service.fetch_lyrics(
                    title=track.title,
                    artist=track.artists[0],
                    duration_seconds=track.duration_seconds,
                    video_id=track.video_id,
                )
                words = None
            if lyrics and not lrc.exists():
                service.save_lyrics(lyrics, path)
                written += int(lrc.is_file())
            if want_words and words:
                written += write_if_changed(yaml_path, words.encode(), overwrite=False)
        except Exception:
            logger.debug("Failed to fetch lyrics for '%s'", track.title, exc_info=True)
        return written
