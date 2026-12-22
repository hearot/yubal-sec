"""Incremental downloads exercised through the public playlist API."""

from collections.abc import Callable
from pathlib import Path
from unittest.mock import MagicMock, patch

from conftest import MockYTMusicClient
from yubal import (
    AudioCodec,
    CancelToken,
    DownloadConfig,
    DownloadError,
    LibraryChanges,
    PlaylistDownloadConfig,
    PlaylistDownloadService,
    VideoType,
)
from yubal.models.ytmusic import Album, AlbumRef, Playlist
from yubal.services.download_service import DownloadService

URL = "https://music.youtube.com/playlist?list=PLsync"


class AudioSource:
    """Offline substitute for the yt-dlp backend."""

    def __init__(self) -> None:
        self.failures: dict[str, str] = {}
        self.requests: list[str] = []

    def download(
        self, video_id: str, output_path: Path, cancel_token: CancelToken | None = None
    ) -> Path:
        self.requests.append(video_id)
        if video_id in self.failures:
            raise DownloadError(self.failures[video_id])
        audio = Path(f"{output_path}.mp3")
        # A few MPEG-1 frames, enough to exercise real ID3 writing and reading.
        audio.write_bytes((b"\xff\xfb\x90\x64" + bytes(413)) * 8)
        return audio


def playlist(*ids: str, title: str = "Mix") -> Playlist:
    return Playlist.model_validate(
        {
            "title": title,
            "tracks": [
                {
                    "videoId": video_id,
                    "videoType": VideoType.ATV,
                    "title": video_id,
                    "artists": [{"name": "Artist"}],
                }
                for video_id in ids
            ],
        }
    )


def service(root: Path, source: AudioSource, data: Playlist) -> PlaylistDownloadService:
    config = PlaylistDownloadConfig(
        download=DownloadConfig(root, codec=AudioCodec.MP3, fetch_lyrics=False),
        apply_replaygain=False,
        playlists_dir="Mixes/Synced",
    )
    return PlaylistDownloadService(
        config,
        client=MockYTMusicClient(playlist=data),
        downloader=DownloadService(config.download, downloader=source),
    )


def test_playlist_reports_only_real_changes_and_ordered_relative_entries(
    tmp_path: Path,
) -> None:
    source = AudioSource()
    sync = service(tmp_path, source, playlist("a", "b", "a", title="My\nMix"))
    first = sync.download_playlist_all(URL)
    assert first.library_changes == LibraryChanges(audio=2, playlists=1)
    assert first.changed_directories == ["Mixes/Synced", "_Unmatched"]
    assert first.playlist_name == "My Mix"
    assert first.playlist_tracks == [
        "_Unmatched/Artist - a [a].mp3",
        "_Unmatched/Artist - b [b].mp3",
        "_Unmatched/Artist - a [a].mp3",
    ]
    assert not first.partial
    second = sync.download_playlist_all(URL)
    assert second.library_changes == LibraryChanges()
    assert not second.changed_directories
    assert second.playlist_tracks == first.playlist_tracks
    assert source.requests == ["a", "b"]


def test_incomplete_extraction_retains_last_published_name_and_tracks(
    tmp_path: Path,
) -> None:
    source = AudioSource()
    full = service(tmp_path, source, playlist("a", "b")).download_playlist_all(URL)
    assert full.m3u_path
    before = full.m3u_path.read_bytes()
    data = playlist("a", "b", title="New Mix")
    data.tracks[-1] = data.tracks[-1].model_copy(update={"video_type": None})
    for incomplete in (data, playlist()):
        partial = service(tmp_path, source, incomplete).download_playlist_all(URL)
        assert partial.partial and partial.playlist_preserved
        assert partial.playlist_name == "Mix"
        assert partial.playlist_tracks == full.playlist_tracks
        assert partial.library_changes == LibraryChanges()
        assert full.m3u_path.read_bytes() == before

    data.tracks[-1] = data.tracks[-1].model_copy(update={"video_type": VideoType.UGC})
    filtered = service(tmp_path, source, data).download_playlist_all(URL)
    assert not filtered.partial
    assert filtered.playlist_name == "New Mix"
    assert filtered.playlist_tracks == full.playlist_tracks[:1]


def test_retry_downloads_only_requested_failures_and_reuses_available_audio(
    tmp_path: Path,
) -> None:
    source = AudioSource()
    full = service(tmp_path, source, playlist("a", "b")).download_playlist_all(URL)
    source.failures = {
        "c": "HTTP Error 503: try again",
        "d": "Authentication required for d",
        "e": "Video e is unavailable (may be region-locked or removed)",
        "f": "No video ID available",
    }
    data = playlist("a", "b", "c", "d", "e", "f")
    partial = service(tmp_path, source, data).download_playlist_all(URL)
    assert partial.partial and partial.playlist_preserved
    assert partial.playlist_tracks == full.playlist_tracks
    assert partial.retryable_ids == ["c"]

    source.requests.clear()
    source.failures.clear()
    retry = service(tmp_path, source, data).download_playlist_all(
        URL,
        retry_ids=partial.retryable_ids,
    )
    assert source.requests == ["c"]
    assert retry.playlist_preserved
    assert retry.library_changes == LibraryChanges(audio=1)
    finished = service(tmp_path, source, data).download_playlist_all(
        URL,
        retry_ids=["d", "e", "f"],
    )
    assert not finished.partial
    assert source.requests == ["c", "d", "e", "f"]
    assert finished.library_changes == LibraryChanges(audio=3, playlists=1)
    assert len(finished.playlist_tracks) == 6


def test_resumed_album_normalizes_verified_tracks_before_publishing_once(
    tmp_path: Path,
) -> None:
    source = AudioSource()
    data = playlist("a", "b")
    for i, track in enumerate(data.tracks):
        data.tracks[i] = track.model_copy(
            update={"album": AlbumRef(id="album", name="Album")}
        )
    album = Album.model_validate(
        {
            "title": "Album",
            "artists": [{"name": "Artist"}],
            "thumbnails": [],
            "tracks": [
                {
                    "videoId": name,
                    "trackNumber": index,
                    "title": name,
                    "artists": [{"name": "Artist"}],
                }
                for index, name in enumerate(("a", "b"), 1)
            ],
        }
    )
    config = PlaylistDownloadConfig(
        download=DownloadConfig(tmp_path, codec=AudioCodec.MP3, fetch_lyrics=False),
        skip_album_m3u=False,
    )
    sync = PlaylistDownloadService(
        config,
        client=MockYTMusicClient(playlist=data, album=album),
        downloader=DownloadService(config.download, downloader=source),
    )
    source.failures["b"] = "timeout"
    with (
        patch("shutil.which", return_value="rsgain"),
        patch("subprocess.run", return_value=MagicMock(returncode=0)) as run,
    ):
        partial = sync.download_playlist_all(URL)
        assert partial.partial
        assert "-a" not in run.call_args.args[0]
        source.failures.clear()
        phases = [step.phase for step in sync.download_playlist(URL)]
        assert phases.index("normalizing") < phases.index("composing")
        command = run.call_args.args[0]
        assert "-a" in command
        assert [Path(arg).name for arg in command if arg.endswith(".mp3")] == [
            "01 - a.mp3",
            "02 - b.mp3",
        ]
        result = sync.get_result()
        assert result and result.library_changes.metadata == 2
        assert sync.download_playlist_all(URL).library_changes == LibraryChanges()
        assert run.call_count == 2

        # A local replacement at an expected path is not a verified album track.
        first, second = [entry.output_path for entry in result.download_results]
        assert first and second
        first.write_bytes(b"personal copy")
        second.unlink()
        resumed = sync.download_playlist_all(URL)
        command = run.call_args.args[0]
        assert "-a" not in command and str(first) not in command
        assert str(second) in command and resumed.library_changes.metadata == 1
        assert first.read_bytes() == b"personal copy"


def test_artist_art_uses_only_an_explicit_artist_thumbnail(
    tmp_path: Path,
    mock_urlopen_response: Callable[..., MagicMock],
) -> None:
    data = playlist("a")
    data.tracks[0] = data.tracks[0].model_copy(
        update={"album": AlbumRef(id="album", name="Album")}
    )
    artist: dict[str, object] = {"name": "Artist", "id": "artist_id"}
    album = {
        "title": "Album",
        "artists": [artist],
        "thumbnails": [],
        "tracks": [
            {"videoId": "a", "trackNumber": 1, "title": "a", "artists": [artist]}
        ],
    }
    config = PlaylistDownloadConfig(
        download=DownloadConfig(tmp_path, codec=AudioCodec.MP3, fetch_lyrics=False),
        apply_replaygain=False,
    )
    source = AudioSource()

    def run() -> LibraryChanges:
        sync = PlaylistDownloadService(
            config,
            client=MockYTMusicClient(
                playlist=data,
                album=Album.model_validate(album),
            ),
            downloader=DownloadService(config.download, downloader=source),
        )
        return sync.download_playlist_all(URL).library_changes

    portrait = tmp_path / "Artist" / "artist.jpg"
    assert run() == LibraryChanges(audio=1)
    assert not portrait.exists()
    artist.update(
        {
            "thumbnails": [
                {
                    "url": "https://example.com/portrait.jpg",
                    "width": 500,
                    "height": 500,
                },
            ]
        }
    )
    with patch(
        "urllib.request.urlopen", return_value=mock_urlopen_response(b"portrait")
    ):
        assert run() == LibraryChanges(covers=1)
        assert portrait.read_bytes() == b"portrait"
        portrait.write_bytes(b"local")
        assert run() == LibraryChanges()
        assert portrait.read_bytes() == b"local"
