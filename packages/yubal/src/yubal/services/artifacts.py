"""Publish playlist sidecars after processing the music files."""

from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from yubal.lib.m3u import write_m3u
from yubal.lib.smart_playlists import PRESETS, write_smart_playlists
from yubal.models.enums import ContentKind, DownloadStatus
from yubal.models.results import DownloadResult
from yubal.models.track import PlaylistInfo, TrackMetadata
from yubal.utils.atomic import write_if_changed
from yubal.utils.cover import fetch_cover, write_playlist_cover
from yubal.utils.playlist import (
    PlaylistHeader,
    is_library_track,
    playlist_header,
    playlist_path,
)


@dataclass(frozen=True)
class ArtifactPaths:
    """Published artifacts, including files left intact from an earlier run."""

    m3u: Path | None = None
    cover: Path | None = None
    changed: frozenset[Path] = frozenset()
    preserved: bool = False
    partial: bool = False

    def __iter__(self) -> Iterator[Path | None]:
        """Keep supporting `m3u, cover = composer.compose(...)`."""
        yield self.m3u
        yield self.cover


class PlaylistArtifactsProtocol(Protocol):
    """Protocol for playlist artifact generation services."""

    def compose(
        self,
        base_path: Path,
        playlist_info: PlaylistInfo,
        results: list[DownloadResult],
        *,
        generate_m3u: bool = True,
        save_cover: bool = True,
        skip_album_m3u: bool = True,
        partial: bool = False,
    ) -> ArtifactPaths:
        """Generate playlist artifacts (M3U file and cover image)."""
        ...


class PlaylistArtifactsService:
    """Keep the last published playlist on incomplete extractions or downloads."""

    def __init__(
        self,
        *,
        ascii_filenames: bool = False,
        playlists_dir: str = "_Playlists",
        smart_playlists: list[str] | None = None,
    ) -> None:
        self._ascii_filenames = ascii_filenames
        self._playlists_dir = playlists_dir
        self._smart_playlists = smart_playlists
        if set(smart_playlists or []) - PRESETS.keys():
            raise ValueError("Unsupported smart playlist preset")

    def compose(
        self,
        base_path: Path,
        playlist_info: PlaylistInfo,
        results: list[DownloadResult],
        *,
        generate_m3u: bool = True,
        save_cover: bool = True,
        skip_album_m3u: bool = True,
        partial: bool = False,
    ) -> ArtifactPaths:
        """Publish available tracks on first sync, protect an earlier M3U on failure."""
        if playlist_info.kind == ContentKind.TRACK:
            return ArtifactPaths()

        tracks = self._collect_successful_tracks_for_playlist(results)
        root = base_path.resolve()
        tracks = [
            (track, path) for track, path in tracks if is_library_track(path, root)
        ]
        partial = (
            partial
            or bool(playlist_info.unavailable_tracks)
            or not tracks
            or len(tracks) != len(results)
        )
        name = playlist_info.title or "Untitled Playlist"
        playlist_id = playlist_info.playlist_id
        album = playlist_info.kind == ContentKind.ALBUM
        generate_m3u = generate_m3u and not (album and skip_album_m3u)

        if generate_m3u:
            existing = playlist_path(
                base_path,
                name,
                playlist_id,
                ascii_filenames=self._ascii_filenames,
                playlists_dir=self._playlists_dir,
            )
            if partial and existing.is_file():
                cover = existing.with_suffix(".jpg")
                return ArtifactPaths(
                    m3u=existing,
                    cover=cover if not cover.is_symlink() and cover.is_file() else None,
                    preserved=True,
                    partial=True,
                )
        if not tracks:
            return ArtifactPaths(partial=True)

        changed: set[Path] = set()
        cover = None
        if save_cover and album:
            cover = self._album_cover(base_path, playlist_info, tracks, changed)
        elif save_cover and playlist_info.cover_url:
            # The M3U records the checksum of the published artwork.
            cover = write_playlist_cover(
                base_path,
                name,
                playlist_id,
                playlist_info.cover_url,
                ascii_filenames=self._ascii_filenames,
                playlists_dir=self._playlists_dir,
                changed=changed,
            )

        m3u = None
        if generate_m3u:
            # A rename changes the header used to recognize generated rules.
            previous = playlist_header(existing)
            m3u = write_m3u(
                base_path,
                name,
                playlist_id,
                tracks,
                ascii_filenames=self._ascii_filenames,
                playlists_dir=self._playlists_dir,
                changed=changed,
            )
            # Never publish rules referring to a missing source playlist.
            changed.update(
                write_smart_playlists(
                    m3u,
                    " ".join(name.splitlines()).strip(),
                    playlist_id,
                    self._smart_playlists,
                    previous=previous if m3u == existing else PlaylistHeader(),
                )
            )
        return ArtifactPaths(m3u, cover, frozenset(changed), partial=partial)

    @staticmethod
    def _album_cover(
        base_path: Path,
        info: PlaylistInfo,
        tracks: list[tuple[TrackMetadata, Path]],
        changed: set[Path],
    ) -> Path | None:
        folders = {path.parent for _, path in tracks}
        if len(folders) != 1:
            return None
        folder = folders.pop()
        if folder == base_path or not folder.resolve().is_relative_to(
            base_path.resolve()
        ):
            return None
        # Artist references normally have no portraits. Use an explicitly
        # supplied one only for an unambiguous Artist/Album location.
        track = tracks[0][0]
        if (
            track.artist_cover_url
            and folder.parent.parent == base_path
            and folder.parent.resolve().is_relative_to(base_path.resolve())
        ):
            PlaylistArtifactsService._local_art(
                folder.parent, "artist", {"artist"}, track.artist_cover_url, changed
            )
        return PlaylistArtifactsService._local_art(
            folder,
            "cover",
            {"cover", "folder", "front"},
            info.cover_url or track.cover_url,
            changed,
        )

    @staticmethod
    def _local_art(
        folder: Path,
        stem: str,
        alternatives: set[str],
        url: str | None,
        changed: set[Path],
    ) -> Path | None:
        cover = folder / f"{stem}.jpg"
        if cover.is_symlink():
            return None
        if cover.is_file():
            return cover
        if not url:
            return None
        # Respect artwork managed by the user or another music application.
        if any(
            path.stem.casefold() in alternatives
            and path.suffix.casefold() in {".jpg", ".jpeg", ".png", ".webp"}
            for path in folder.iterdir()
        ):
            return None
        data = fetch_cover(url)
        if data and write_if_changed(cover, data, overwrite=False):
            changed.add(cover)
            return cover
        return None

    def _collect_successful_tracks_for_playlist(
        self, results: list[DownloadResult]
    ) -> list[tuple[TrackMetadata, Path]]:
        """Only publish paths still present after the download phase."""
        return [
            (result.track, result.output_path)
            for result in results
            if result.status in (DownloadStatus.SUCCESS, DownloadStatus.SKIPPED)
            and result.output_path
            and result.output_path.is_file()
        ]
