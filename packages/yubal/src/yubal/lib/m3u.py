"""M3U playlist file generation utilities.

M3U files are written with UTF-8 encoding, which is the modern standard
supported by most media players.
"""

import logging
from os.path import relpath
from pathlib import Path, PureWindowsPath

from yubal.models.track import TrackMetadata
from yubal.utils.atomic import write_if_changed
from yubal.utils.playlist import (
    COVER_PREFIX,
    ID_PREFIX,
    cover_checksum,
    is_library_track,
    playlist_header,
    playlist_path,
)

logger = logging.getLogger(__name__)


def _single_line(text: str) -> str:
    """Keep a title on its line: each line of an M3U file is an entry."""
    return " ".join(text.splitlines()).strip()


def published_playlist(
    base_path: Path, m3u: Path | None
) -> tuple[str | None, list[str]]:
    """Return the published name and ordered music-root-relative paths.

    Read the actual playlist because a partial run may have kept an earlier one.
    Never export a reference outside the library.
    """
    root = base_path.resolve()
    if not m3u or not is_library_track(m3u, root) or not m3u.is_file():
        return None, []
    title = None
    entries = []
    with m3u.open(encoding="utf-8-sig", errors="replace") as stream:
        for line in stream:
            line = line.rstrip("\r\n")
            if line.startswith("#PLAYLIST:"):
                title = line.removeprefix("#PLAYLIST:")
            elif line and not line.startswith("#"):
                if PureWindowsPath(line).anchor or "://" in line:
                    continue
                path = m3u.parent / line.replace("\\", "/")
                if is_library_track(path, root):
                    entries.append(path.resolve().relative_to(root).as_posix())
    return title, entries


def generate_m3u(
    tracks: list[tuple[TrackMetadata, Path]],
    m3u_path: Path,
    playlist_name: str,
    *,
    playlist_id: str | None = None,
    cover_digest: str | None = None,
) -> str:
    """Generate M3U playlist content with paths relative to the M3U file location.

    Creates an extended M3U format file with track duration and title information.
    Emits a ``#PLAYLIST:`` directive so players (Navidrome, VLC, Plex, MPD, etc.)
    display the playlist by its name rather than by the on-disk filename, which
    includes a collision-avoiding ID suffix.

    Args:
        tracks: List of tuples containing (TrackMetadata, file_path) for each track.
        m3u_path: Path where the M3U file will be written (used for relative paths).
        playlist_name: Human-readable playlist name (used for ``#PLAYLIST:``).

    Returns:
        M3U file content as a string.

    Example:
        >>> from pathlib import Path
        >>> tracks = [(track_meta, Path("/music/Artist/2024 - Album/01 - Song.opus"))]
        >>> m3u_path = Path("/music/Playlists/My Playlist.m3u")
        >>> content = generate_m3u(tracks, m3u_path, "My Playlist")
        >>> print(content)
        #EXTM3U
        #PLAYLIST:My Playlist
        #EXTINF:-1,Artist One; Artist Two - Song Title
        ../Artist/2024 - Album/01 - Song.opus
    """
    lines = ["#EXTM3U", f"#PLAYLIST:{_single_line(playlist_name)}"]
    if playlist_id:
        lines.append(f"{ID_PREFIX}{_single_line(playlist_id)}")
    if cover_digest:
        lines.append(f"{COVER_PREFIX}{_single_line(cover_digest)}")

    for track, file_path in tracks:
        # Get duration from track metadata, use -1 if unknown
        duration = track.duration_seconds if track.duration_seconds is not None else -1

        # Format: Artist - Title
        display_title = _single_line(f"{track.artist} - {track.title}")

        # EXTINF line: #EXTINF:duration,display title
        lines.append(f"#EXTINF:{duration},{display_title}")

        # Relative path from M3U file location to track file
        # Note: pathlib.Path.relative_to() doesn't support going up with '..'
        # so we use os.path.relpath which handles this correctly
        try:
            relative_path = relpath(file_path, m3u_path.parent)
        except ValueError:
            # Fall back to absolute if on different drives (Windows)
            relative_path = str(file_path)
        entry = Path(relative_path).as_posix()
        if "\r" in entry or "\n" in entry:
            raise ValueError("Invalid multiline M3U path")
        lines.append(f"./{entry}" if entry.startswith("#") else entry)

    # Ensure trailing newline
    return "\n".join(lines) + "\n"


def write_m3u(
    base_path: Path,
    playlist_name: str,
    playlist_id: str,
    tracks: list[tuple[TrackMetadata, Path]],
    *,
    ascii_filenames: bool = False,
    playlists_dir: str = "_Playlists",
    changed: set[Path] | None = None,
) -> Path:
    """Write an M3U playlist file to the Playlists folder.

    Creates the Playlists directory if it doesn't exist.
    Sanitizes the playlist name for safe filesystem usage.
    Appends a truncated playlist ID to avoid filename collisions.

    Args:
        base_path: Base directory for downloads (e.g., /music or ./data).
        playlist_name: Name of the playlist (will be sanitized for filename).
        playlist_id: Unique playlist ID (last 8 chars appended to filename).
        tracks: List of tuples containing (TrackMetadata, file_path) for each track.
        ascii_filenames: If True, transliterate unicode to ASCII in filenames.

    Returns:
        Path to the written M3U file.

    Example:
        >>> from pathlib import Path
        >>> tracks = [(track_meta, Path("/music/Artist/2024 - Album/01 - Song.opus"))]
        >>> m3u_path = write_m3u(Path("/music"), "My Favorites", "PLxyz123abc", tracks)
        >>> print(m3u_path)
        /music/_Playlists/My Favorites [z123abc].m3u
    """
    m3u_path = playlist_path(
        base_path,
        playlist_name,
        playlist_id,
        ascii_filenames=ascii_filenames,
        playlists_dir=playlists_dir,
    )

    root = base_path.resolve()
    if not all(is_library_track(path, root) for _, path in tracks):
        raise ValueError("Invalid track path or track outside the library")
    cover = m3u_path.with_suffix(".jpg")
    digest = (
        cover_checksum(cover)
        if changed and cover in changed
        else playlist_header(m3u_path).cover_digest
    )
    content = generate_m3u(
        tracks,
        m3u_path,
        playlist_name,
        playlist_id=playlist_id,
        cover_digest=digest,
    )
    if write_if_changed(m3u_path, content.encode()) and changed is not None:
        changed.add(m3u_path)

    return m3u_path
