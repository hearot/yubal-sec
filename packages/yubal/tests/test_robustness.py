"""Tests for input that is unusual, hostile or broken.

Everything here comes from outside (YouTube's metadata, the user's files, the
network): none of it may write outside the library, nor make a whole job fail.
"""

import sqlite3
import subprocess
from collections.abc import Callable
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
from conftest import MockYTMusicClient
from yubal.client import YTMusicClient
from yubal.config import AudioCodec, DownloadConfig
from yubal.exceptions import CancellationError
from yubal.lib.m3u import generate_m3u
from yubal.models.cancel import CancelToken
from yubal.models.enums import ContentKind, MatchResult, VideoType
from yubal.models.track import TrackMetadata
from yubal.models.ytmusic import Album, Playlist, PlaylistTrack
from yubal.services import MetadataExtractorService
from yubal.services.cache import ExtractionCache
from yubal.services.download_service import (
    DownloadService,
    DownloadStatus,
    YTDLPDownloader,
    _use_output_path_as_is,
)
from yubal.services.replaygain import ReplayGainService
from yubal.utils import cover
from yubal.utils.cookies import parse_netscape_cookies
from yubal.utils.cover import CoverCache
from yubal.utils.filename import (
    build_track_path,
    build_unmatched_track_path,
    clean_filename,
)


def make_track(**overrides: object) -> TrackMetadata:
    fields: dict[str, object] = {
        "source_video_id": "vid123",
        "atv_video_id": "vid123",
        "title": "Song",
        "artists": ["Artist"],
        "album": "Album",
        "album_artists": ["Artist"],
        "track_number": 1,
        "total_tracks": 10,
        "year": "2024",
        "video_type": VideoType.ATV,
    }
    fields.update(overrides)
    return TrackMetadata.model_validate(fields)


@pytest.fixture
def config(tmp_path: Path) -> DownloadConfig:
    return DownloadConfig(
        base_path=tmp_path, codec=AudioCodec.OPUS, quality=0, quiet=True
    )


class TestPathsStayInTheLibrary:
    @pytest.mark.parametrize("name", [".", "..", "...", ". .", " .. "])
    def test_dots_are_not_a_filename(self, name: str) -> None:
        assert clean_filename(name) == ""

    def test_names_with_dots_are_kept(self) -> None:
        assert clean_filename("...Baby One More Time") == "...Baby One More Time"
        assert clean_filename("R.E.M.") != ""

    @pytest.mark.parametrize(
        ("artist", "year", "album", "title"),
        [
            ("..", None, "..", "x"),
            ("..", "2024", "..", ".."),
            (".", None, ".", "."),
            ("Artist", "../..", "Album", "x"),
            ("Artist", "..", "..", "x"),
        ],
    )
    def test_track_path_cannot_climb(
        self, tmp_path: Path, artist: str, year: str | None, album: str, title: str
    ) -> None:
        path = build_track_path(tmp_path, artist, year, album, 1, title)

        assert ".." not in path.relative_to(tmp_path).parts
        assert len(path.relative_to(tmp_path).parts) == 3
        assert path.resolve().is_relative_to(tmp_path.resolve())

    def test_unmatched_track_path_cannot_climb(self, tmp_path: Path) -> None:
        path = build_unmatched_track_path(tmp_path, "..", "..", "../../x")

        assert path.parent == tmp_path / "_Unmatched"


class TestCookiesParsing:
    def test_reads_httponly_cookies(self, tmp_path: Path) -> None:
        cookies = tmp_path / "cookies.txt"
        cookies.write_text(
            "# Netscape HTTP Cookie File\n"
            "#HttpOnly_.youtube.com\tTRUE\t/\tTRUE\t0\tHSID\thsid-value\n"
            ".youtube.com\tTRUE\t/\tTRUE\t0\tSID\tsid-value\n"
            "# a comment\twith\ttabs\tin\tit\tname\tvalue\n",
            encoding="utf-8",
        )

        assert parse_netscape_cookies(cookies) == {
            "HSID": "hsid-value",
            "SID": "sid-value",
        }

    def test_survives_bytes_that_are_not_utf8(self, tmp_path: Path) -> None:
        cookies = tmp_path / "cookies.txt"
        cookies.write_bytes(
            b"# caf\xe9\n.youtube.com\tTRUE\t/\tTRUE\t0\tSID\tsid-value\n"
        )

        assert parse_netscape_cookies(cookies) == {"SID": "sid-value"}


class TestOddMetadataFromYouTube:
    def test_playlist_track_without_duration_or_thumbnails(self) -> None:
        client = YTMusicClient.__new__(YTMusicClient)
        raw = {
            "videoId": "abc",
            "title": "Song",
            "artists": None,
            "thumbnails": None,
        }

        track = PlaylistTrack.model_validate(client._normalize_playlist_track(raw))

        assert track.duration_seconds is None
        assert track.thumbnails == []
        assert track.artists == []

    def test_album_with_an_unavailable_track(self) -> None:
        album = Album.model_validate(
            {
                "title": "Album",
                "artists": [{"name": "Artist"}],
                "thumbnails": [],
                "tracks": [
                    {
                        "videoId": "a",
                        "title": "One",
                        "trackNumber": 1,
                        "duration_seconds": 100,
                    },
                    {
                        "videoId": None,
                        "title": "Two",
                        "artists": None,
                        "trackNumber": None,
                    },
                ],
            }
        )

        assert album.tracks[1].video_id is None
        assert album.tracks[1].track_number is None
        assert album.tracks[1].artists == []

    def test_album_is_complete_without_its_unavailable_tracks(self) -> None:
        album = Album.model_validate(
            {
                "title": "Album",
                "artists": [{"name": "Artist"}],
                "thumbnails": [],
                "tracks": [
                    {"videoId": "a", "title": "One", "trackNumber": 1},
                    {"videoId": None, "title": "Two", "trackNumber": None},
                ],
            }
        )
        playlist = Playlist.model_validate(
            {
                "title": "Album",
                "tracks": [
                    {
                        "videoId": "a",
                        "videoType": "MUSIC_VIDEO_TYPE_ATV",
                        "title": "One",
                        "artists": [{"name": "Artist"}],
                        "album": {"id": "album1", "name": "Album"},
                    }
                ],
            }
        )
        service = MetadataExtractorService(MockYTMusicClient(album=album))

        kind = service._classify_playlist_as_album_or_playlist(
            "OLAK5uy_album", playlist.tracks
        )

        assert kind == ContentKind.ALBUM

    def test_track_without_artists_does_not_abort_the_extraction(self) -> None:
        playlist = Playlist.model_validate(
            {
                "title": "Mix",
                "tracks": [
                    {
                        "videoId": "noartist",
                        "videoType": "MUSIC_VIDEO_TYPE_ATV",
                        "title": "Orphan",
                        "artists": [],
                        "album": {"id": "album1", "name": "Album"},
                    },
                ],
            }
        )
        # get_album fails (no album configured): the track falls back to what
        # the playlist says, which has no artist at all.
        service = MetadataExtractorService(MockYTMusicClient(playlist=playlist))

        results = [
            p.track
            for p in service.extract("https://music.youtube.com/playlist?list=PLx")
            if p.track is not None
        ]

        assert len(results) == 1
        assert results[0].artists == ["Unknown Artist"]


class TestExtractionCache:
    def test_error_fallbacks_are_not_cached(self, tmp_path: Path) -> None:
        with ExtractionCache(tmp_path) as cache:
            cache.add(make_track(track_number=None, total_tracks=None))
            cache.add(make_track(source_video_id="ok"))

            assert cache.get("vid123") is None
            assert cache.get("ok") is not None

    def test_old_fallback_entries_are_ignored(self, tmp_path: Path) -> None:
        degraded = make_track(track_number=None, total_tracks=None)
        with ExtractionCache(tmp_path) as cache:
            assert cache._conn is not None
            cache._conn.execute(
                "INSERT INTO cache (video_id, metadata) VALUES (?, ?)",
                (degraded.source_video_id, degraded.model_dump_json()),
            )
            cache._conn.commit()

            assert cache.get("vid123") is None

    def test_unmatched_tracks_are_still_not_cached(self, tmp_path: Path) -> None:
        with ExtractionCache(tmp_path) as cache:
            cache.add(make_track(match_result=MatchResult.UNMATCHED))

            assert cache.get("vid123") is None

    def test_broken_database_does_not_raise(self, tmp_path: Path) -> None:
        (tmp_path / "extraction_cache.db").write_bytes(b"this is not sqlite" * 100)

        with ExtractionCache(tmp_path) as cache:
            assert cache.get("vid123") is None
            cache.add(make_track())

    def test_read_error_does_not_raise(self, tmp_path: Path) -> None:
        with ExtractionCache(tmp_path) as cache:
            conn = MagicMock()
            conn.execute.side_effect = sqlite3.OperationalError("database is locked")
            real, cache._conn = cache._conn, conn
            try:
                assert cache.get("vid123") is None
            finally:
                cache._conn = real


class TestYtDlpDownloader:
    def test_percent_in_the_path_is_not_a_template(
        self, config: DownloadConfig, tmp_path: Path
    ) -> None:
        downloader = YTDLPDownloader(config)

        opts = downloader._build_yt_dlp_options(tmp_path / "50%(id)s off - 100%")

        assert opts["outtmpl"] == str(tmp_path / "50%%(id)s off - 100%%")

    def test_names_are_not_expanded_like_a_shell_would(
        self,
        config: DownloadConfig,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        import yt_dlp

        monkeypatch.setenv("YUBAL_TEST_SECRET", "leaked")
        monkeypatch.setenv("HOME", str(tmp_path / "home"))
        output = tmp_path / "$YUBAL_TEST_SECRET" / "${HOME} - 100%" / "~ $HOME"
        opts = YTDLPDownloader(config)._build_yt_dlp_options(output)

        with yt_dlp.YoutubeDL(opts) as ydl:
            _use_output_path_as_is(ydl)
            filename = ydl.prepare_filename({"id": "abc123", "ext": "webm"})

        assert Path(filename) == output
        assert "leaked" not in filename

    def test_partial_files_of_names_with_brackets_are_removed(
        self, config: DownloadConfig, tmp_path: Path
    ) -> None:
        output = tmp_path / "Artist - Title [abc123]"
        partial = tmp_path / "Artist - Title [abc123].webm.part"
        other = tmp_path / "Artist - Title a.webm.part"
        partial.touch()
        other.touch()

        YTDLPDownloader(config)._cleanup_partial_downloads(output)

        assert not partial.exists()
        assert other.exists()

    def test_cancelled_download_leaves_no_untagged_file(
        self, config: DownloadConfig, tmp_path: Path
    ) -> None:
        from yt_dlp.utils import DownloadCancelled

        output = tmp_path / "01 - Song"
        converted = tmp_path / "01 - Song.opus"
        neighbour = tmp_path / "02 - Song.opus"
        neighbour.touch()

        def cancelled_while_converting(urls: list[str]) -> None:
            output.touch()
            converted.touch()
            raise DownloadCancelled("Download cancelled")

        with patch("yt_dlp.YoutubeDL") as ydl:
            ydl.return_value.__enter__.return_value.download = (
                cancelled_while_converting
            )
            with pytest.raises(CancellationError):
                YTDLPDownloader(config).download("vid", output, CancelToken())

        assert not output.exists()
        assert not converted.exists()
        assert neighbour.exists()

    @pytest.mark.skipif(
        not hasattr(Path, "chmod") or __import__("os").name == "nt",
        reason="POSIX file modes",
    )
    def test_temporary_cookies_copy_stays_private(
        self, config: DownloadConfig, tmp_path: Path
    ) -> None:
        cookies = tmp_path / "cookies.txt"
        cookies.write_text("secret", encoding="utf-8")
        cookies.chmod(0o644)
        modes: list[int] = []

        def record_mode(opts: dict[str, object]) -> MagicMock:
            modes.append(Path(str(opts["cookiefile"])).stat().st_mode & 0o777)
            return MagicMock()

        with patch("yt_dlp.YoutubeDL", side_effect=record_mode):
            YTDLPDownloader(config, cookies_path=cookies).download(
                "vid", tmp_path / "out"
            )

        assert modes == [0o600]


class TestDownloadService:
    def test_unexpected_error_fails_the_track_only(
        self, config: DownloadConfig
    ) -> None:
        downloader = MagicMock()
        downloader.download.side_effect = OSError("No space left on device")
        service = DownloadService(config, downloader)

        result = service.download_track(make_track())

        assert result.status == DownloadStatus.FAILED
        assert result.error == "No space left on device"

    def test_cancellation_is_not_swallowed(self, config: DownloadConfig) -> None:
        downloader = MagicMock()
        downloader.download.side_effect = CancellationError("Download cancelled")
        service = DownloadService(config, downloader)

        with pytest.raises(CancellationError):
            service.download_track(make_track())

    def test_lyrics_error_does_not_fail_the_track(
        self, config: DownloadConfig, tmp_path: Path
    ) -> None:
        audio = tmp_path / "song.opus"
        audio.touch()
        downloader = MagicMock()
        downloader.download.return_value = audio
        lyrics = MagicMock()
        lyrics.fetch_lyrics.side_effect = ValueError("not JSON")
        service = DownloadService(config, downloader, lyrics_service=lyrics)

        with patch("yubal.services.download_service.fetch_cover", return_value=None):
            result = service.download_track(make_track(duration_seconds=100))

        assert result.status == DownloadStatus.SUCCESS
        lyrics.fetch_lyrics.assert_called_once()


class TestReplayGain:
    def test_paths_cannot_be_read_as_options(self) -> None:
        cmd = ReplayGainService()._build_command(
            [Path("-M-/Album/01 - Song.opus"), Path("/music/-M-/02.opus")],
            AudioCodec.OPUS,
            album_mode=True,
        )

        files = cmd[-2:]
        assert files[0] == f"./{Path('-M-/Album/01 - Song.opus')}"
        assert files[1] == str(Path("/music/-M-/02.opus"))
        assert not any(f.startswith("-") for f in files)

    def test_output_that_is_not_utf8_does_not_raise(self, tmp_path: Path) -> None:
        audio = tmp_path / "a.opus"
        audio.touch()
        service = ReplayGainService()

        def run(cmd: list[str], **kwargs: object) -> subprocess.CompletedProcess[str]:
            assert kwargs["encoding"] == "utf-8"
            assert kwargs["errors"] == "replace"
            return subprocess.CompletedProcess(cmd, 1, stdout="", stderr="caf�")

        with (
            patch.object(service, "is_available", return_value=True),
            patch("yubal.services.replaygain.subprocess.run", side_effect=run),
        ):
            assert service.apply_replaygain([audio], AudioCodec.OPUS) is False


class TestM3U:
    def test_titles_cannot_add_entries(self, tmp_path: Path) -> None:
        track = make_track(title="Song\n/etc/passwd\r\n#EXTINF:1,x")
        audio = tmp_path / "Artist" / "song.opus"

        content = generate_m3u(
            [(track, audio)], tmp_path / "Playlists" / "p.m3u", "Name\n../../x"
        )

        lines = content.splitlines()
        assert len(lines) == 4
        assert lines[1] == "#PLAYLIST:Name ../../x"
        assert lines[2].startswith("#EXTINF:")
        assert "/etc/passwd" not in lines[3]


class TestCoverFetch:
    @pytest.mark.parametrize(
        "url",
        ["file:///etc/passwd", "ftp://example.com/cover.jpg", "data:image/png,x"],
    )
    def test_only_http_urls_are_fetched(self, url: str) -> None:
        with patch("yubal.utils.cover.urllib.request.urlopen") as urlopen:
            assert CoverCache().fetch(url) is None

        urlopen.assert_not_called()

    def test_oversized_cover_is_ignored(
        self,
        mock_urlopen_response: Callable[..., MagicMock],
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        monkeypatch.setattr(cover, "MAX_COVER_BYTES", 10)
        response = mock_urlopen_response(b"x" * 11)

        with patch("yubal.utils.cover.urllib.request.urlopen", return_value=response):
            assert CoverCache().fetch("https://example.com/big.jpg") is None

        response.read.assert_called_once_with(11)

    def test_cache_is_bounded(
        self,
        mock_urlopen_response: Callable[..., MagicMock],
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        monkeypatch.setattr(cover, "MAX_CACHED_COVERS", 2)
        cache = CoverCache()

        with patch(
            "yubal.utils.cover.urllib.request.urlopen",
            side_effect=lambda *a, **k: mock_urlopen_response(b"image"),
        ) as urlopen:
            for name in ("a", "b", "a", "c"):
                cache.fetch(f"https://example.com/{name}.jpg")
            assert len(cache) == 2
            # "a" was used after "b": "b" is the one that went
            cache.fetch("https://example.com/a.jpg")
            assert urlopen.call_count == 3
            cache.fetch("https://example.com/b.jpg")
            assert urlopen.call_count == 4
