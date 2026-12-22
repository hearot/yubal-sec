"""Use the full source ID to keep the original playlist and cover filenames."""

import hashlib
import re
from pathlib import Path, PureWindowsPath
from typing import NamedTuple

from yubal.utils.filename import format_playlist_filename

ID_PREFIX = "#YUBAL-ID:"
COVER_PREFIX = "#YUBAL-COVER-SHA256:"


def cover_checksum(path: Path) -> str:
    """Fingerprint a published cover so subsequent edits can be respected."""
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def is_library_track(path: Path, root: Path) -> bool:
    """Keep local links and unsafe path text out of imported playlists."""
    try:
        return (
            "\n" not in str(path)
            and "\r" not in str(path)
            and not path.is_symlink()
            and path.resolve().is_relative_to(root)
        )
    except (OSError, RuntimeError, ValueError):
        return False


class PlaylistHeader(NamedTuple):
    title: str | None = None
    playlist_id: str | None = None
    legacy: bool = False
    cover_digest: str | None = None


def playlist_header(path: Path) -> PlaylistHeader:
    """Recognize generated headers without parsing every track on each sync."""
    if path.is_symlink() or not path.is_file():
        return PlaylistHeader()
    with path.open(encoding="utf-8-sig", errors="replace") as stream:
        if stream.readline(64).rstrip() != "#EXTM3U":
            return PlaylistHeader()
        name = stream.readline(8192).rstrip()
        if not name.startswith("#PLAYLIST:"):
            return PlaylistHeader()
        title = name.removeprefix("#PLAYLIST:")
        marker = stream.readline(4096).rstrip()
        if marker.startswith(ID_PREFIX):
            digest = stream.readline(128).rstrip()
            return PlaylistHeader(
                title,
                marker.removeprefix(ID_PREFIX),
                cover_digest=digest.removeprefix(COVER_PREFIX)
                if digest.startswith(COVER_PREFIX)
                else None,
            )
        return PlaylistHeader(title, legacy=marker.startswith("#EXTINF:"))


def playlist_path(
    base_path: Path,
    title: str,
    playlist_id: str,
    *,
    playlists_dir: str = "_Playlists",
    ascii_filenames: bool = False,
) -> Path:
    """Find a previously published M3U, retaining the legacy short ID suffix."""
    if not re.fullmatch(r"[a-zA-Z0-9_-]+", playlist_id):
        raise ValueError("Invalid playlist ID")
    relative = PureWindowsPath(playlists_dir)
    directory = base_path.joinpath(*relative.parts)
    if (
        relative.anchor
        or ".." in relative.parts
        or not directory.resolve().is_relative_to(base_path.resolve())
    ):
        raise ValueError("Playlist directory must be inside the music library")

    def candidate(name: str) -> Path:
        stem = format_playlist_filename(
            name, playlist_id, ascii_filenames=ascii_filenames
        )
        return directory / f"{stem}.m3u"

    path = candidate(title)
    if not directory.is_dir():
        return path

    # Never infer ownership merely because the last eight characters match.
    # An unmarked pre-upgrade file can be adopted at its exact old filename.
    suffix = f"[{playlist_id[-8:]}].m3u".casefold()
    current = playlist_header(path)
    if current.playlist_id == playlist_id:
        return path
    for existing in directory.iterdir():
        if existing == path or not existing.name.casefold().endswith(suffix):
            continue
        if playlist_header(existing).playlist_id == playlist_id:
            return existing
    if current.legacy and current.title == " ".join(title.splitlines()).strip():
        return path
    index = 2
    while path.is_symlink() or path.exists():
        path = candidate(f"{index} - {title}")
        index += 1
    return path
