"""Tests for PlaylistArtifactsService."""

import json
import sys
from collections.abc import Callable
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
from yubal.lib.smart_playlists import write_smart_playlists
from yubal.models.enums import ContentKind, DownloadStatus, VideoType
from yubal.models.results import DownloadResult
from yubal.models.track import PlaylistInfo, TrackMetadata
from yubal.services.artifacts import PlaylistArtifactsProtocol, PlaylistArtifactsService


class TestPlaylistArtifactsProtocol:
    """Tests for PlaylistArtifactsProtocol conformance."""

    def test_service_conforms_to_protocol(self) -> None:
        """PlaylistArtifactsService should satisfy PlaylistArtifactsProtocol."""
        service: PlaylistArtifactsProtocol = PlaylistArtifactsService()
        # Type check verifies conformance; runtime check verifies instantiation
        assert service is not None


@pytest.fixture
def composer() -> PlaylistArtifactsService:
    """Create a composer service instance."""
    return PlaylistArtifactsService()


@pytest.fixture
def playlist_info() -> PlaylistInfo:
    """Create sample playlist info."""
    return PlaylistInfo(
        playlist_id="PLtest123",
        title="Test Playlist",
        cover_url="https://example.com/cover.jpg",
        kind=ContentKind.PLAYLIST,
    )


@pytest.fixture
def album_playlist_info() -> PlaylistInfo:
    """Create sample album playlist info."""
    return PlaylistInfo(
        playlist_id="OLAK5uy_test123",
        title="Test Album",
        cover_url="https://example.com/album.jpg",
        kind=ContentKind.ALBUM,
    )


@pytest.fixture
def sample_track() -> TrackMetadata:
    """Create a sample track."""
    return TrackMetadata(
        omv_video_id="omv123",
        atv_video_id="atv123",
        title="Test Song",
        artists=["Test Artist"],
        album="Test Album",
        album_artists=["Test Artist"],
        track_number=1,
        total_tracks=10,
        year="2024",
        cover_url="https://example.com/track.jpg",
        video_type=VideoType.ATV,
    )


@pytest.fixture
def download_results(
    sample_track: TrackMetadata, tmp_path: Path
) -> list[DownloadResult]:
    """Create sample download results."""
    track_path = tmp_path / "Artist" / "2024 - Album" / "01 - Song.opus"
    track_path.parent.mkdir(parents=True, exist_ok=True)
    track_path.write_bytes(b"audio")

    return [
        DownloadResult(
            track=sample_track,
            status=DownloadStatus.SUCCESS,
            output_path=track_path,
            video_id_used="atv123",
        ),
    ]


class TestPlaylistArtifactsService:
    """Tests for PlaylistArtifactsService."""

    def test_smart_playlists_require_a_source_file(self, tmp_path: Path) -> None:
        source = tmp_path / "Mix.m3u"
        assert not write_smart_playlists(source, "Mix", "PLmix", ["favorites"])
        assert not list(tmp_path.iterdir())
        source.write_text("#EXTM3U\n#PLAYLIST:Mix\n#YUBAL-ID:PLmix\n", encoding="utf-8")
        assert write_smart_playlists(source, "Mix", "PLmix", ["favorites"]) == {
            source.with_suffix(".favorites.nsp")
        }

    def test_failed_first_playlist_write_leaves_no_smart_playlists(
        self,
        tmp_path: Path,
        playlist_info: PlaylistInfo,
        download_results: list[DownloadResult],
    ) -> None:
        composer = PlaylistArtifactsService(smart_playlists=["favorites"])
        with (
            patch("yubal.services.artifacts.write_m3u", side_effect=OSError),
            pytest.raises(OSError),
        ):
            composer.compose(
                tmp_path, playlist_info, download_results, save_cover=False
            )
        assert not list(tmp_path.rglob("*.nsp"))

    def test_failed_playlist_rename_preserves_rules_and_custom_cover(
        self,
        tmp_path: Path,
        playlist_info: PlaylistInfo,
        download_results: list[DownloadResult],
    ) -> None:
        composer = PlaylistArtifactsService(smart_playlists=["favorites"])
        source = composer.compose(
            tmp_path, playlist_info, download_results, save_cover=False
        ).m3u
        assert source
        rules = source.with_suffix(".favorites.nsp")
        original = rules.read_bytes()
        cover = source.with_suffix(".jpg")
        cover.write_bytes(b"custom")
        renamed = playlist_info.model_copy(update={"title": "New Mix"})
        with (
            patch("yubal.services.artifacts.write_m3u", side_effect=OSError),
            pytest.raises(OSError),
        ):
            composer.compose(tmp_path, renamed, download_results)
        assert rules.read_bytes() == original
        assert cover.read_bytes() == b"custom"
        result = composer.compose(tmp_path, renamed, download_results)
        assert result.m3u == source
        assert json.loads(rules.read_bytes())["name"] == "New Mix - Favorites"
        assert cover.read_bytes() == b"custom"

    def test_remote_playlist_cover_refresh_respects_replaced_artwork(
        self,
        tmp_path: Path,
        playlist_info: PlaylistInfo,
        download_results: list[DownloadResult],
        mock_urlopen_response: Callable[..., MagicMock],
    ) -> None:
        composer = PlaylistArtifactsService()

        def sync(version: str) -> Path:
            data = playlist_info.model_copy(
                update={"cover_url": f"https://example.com/image-{version}.jpg"}
            )
            response = mock_urlopen_response(version.encode())
            with patch("urllib.request.urlopen", return_value=response):
                result = composer.compose(tmp_path, data, download_results)
            assert result.m3u and result.cover
            assert result.cover == result.m3u.with_suffix(".jpg")
            return result.cover

        assert sync("first").read_bytes() == b"first"
        cover = sync("second")
        assert cover.read_bytes() == b"second"

        def delayed_cover(*args: object, **kwargs: object) -> MagicMock:
            cover.write_bytes(b"edited")
            return mock_urlopen_response(b"downloaded")

        latest = playlist_info.model_copy(
            update={"cover_url": "https://example.com/image-updated.jpg"}
        )
        with patch("urllib.request.urlopen", side_effect=delayed_cover):
            composer.compose(tmp_path, latest, download_results)
        assert cover.read_bytes() == b"edited"
        assert sync("third").read_bytes() == b"edited"
        assert sync("fourth").read_bytes() == b"edited"

    def test_publishing_a_staged_track_never_overwrites_a_new_local_file(
        self, tmp_path: Path
    ) -> None:
        from yubal.utils.atomic import publish_new_file

        staged = tmp_path / "stage.opus"
        staged.write_bytes(b"download")
        destination = tmp_path / "local.opus"
        destination.write_bytes(b"mine")
        with pytest.raises(FileExistsError):
            publish_new_file(staged, destination)
        assert destination.read_bytes() == b"mine"
        publish_new_file(staged, tmp_path / "new.opus")
        assert (tmp_path / "new.opus").read_bytes() == b"download"

    @pytest.mark.skipif(sys.platform != "linux", reason="Linux renameat2")
    def test_album_art_can_be_published_on_a_mount_without_hard_links(
        self,
        tmp_path: Path,
        album_playlist_info: PlaylistInfo,
        download_results: list[DownloadResult],
        mock_urlopen_response: Callable[..., MagicMock],
    ) -> None:
        album_playlist_info = album_playlist_info.model_copy(
            update={"cover_url": "https://example.com/nas.jpg"}
        )
        with (
            patch("os.link", side_effect=OSError("hard links unsupported")),
            patch("urllib.request.urlopen", return_value=mock_urlopen_response(b"art")),
        ):
            result = PlaylistArtifactsService().compose(
                tmp_path, album_playlist_info, download_results
            )
        assert result.cover and result.cover.read_bytes() == b"art"

    def test_disabling_presets_retires_only_unchanged_generated_files(
        self,
        tmp_path: Path,
        playlist_info: PlaylistInfo,
        download_results: list[DownloadResult],
    ) -> None:
        enabled = PlaylistArtifactsService(
            smart_playlists=["favorites", "never_played"]
        )
        files = enabled.compose(
            tmp_path, playlist_info, download_results, save_cover=False
        )
        assert files.m3u
        edited = files.m3u.with_suffix(".favorites.nsp")
        generated = files.m3u.with_suffix(".unplayed.nsp")
        edited.write_text('{"name":"Local"}', encoding="utf-8")
        local = files.m3u.with_suffix(".rediscover.nsp")
        local.write_text("custom", encoding="utf-8")
        renamed = playlist_info.model_copy(update={"title": "New Mix"})
        enabled.compose(tmp_path, renamed, download_results, save_cover=False)
        assert edited.read_text(encoding="utf-8") == '{"name":"Local"}'
        assert json.loads(generated.read_bytes())["name"] == "New Mix - Never Played"
        # A manual download without subscription settings should leave them on.
        manual = PlaylistArtifactsService().compose(
            tmp_path, renamed, download_results, save_cover=False
        )
        assert not manual.changed and generated.exists()
        retired = PlaylistArtifactsService(smart_playlists=[]).compose(
            tmp_path,
            renamed,
            download_results,
            save_cover=False,
        )
        assert not generated.exists()
        assert retired.changed == {generated}
        assert local.read_text(encoding="utf-8") == "custom"
        assert edited.read_text(encoding="utf-8") == '{"name":"Local"}'

    def test_smart_playlists_reference_source_m3u_in_custom_folder(
        self,
        tmp_path: Path,
        playlist_info: PlaylistInfo,
        download_results: list[DownloadResult],
    ) -> None:
        composer = PlaylistArtifactsService(
            playlists_dir="Mixes/Synced",
            smart_playlists=["favorites", "never_played", "rediscover"],
        )
        files = composer.compose(
            tmp_path, playlist_info, download_results, save_cover=False
        )
        assert files.m3u and files.m3u.parent == tmp_path / "Mixes" / "Synced"
        assert "../../Artist/" in files.m3u.read_text(encoding="utf-8")
        nsp = list(files.m3u.parent.glob("*.nsp"))
        assert len(nsp) == 3
        assert files.changed == {*nsp, files.m3u}
        rules = [json.loads(p.read_bytes())["all"] for p in nsp]
        assert all(
            rule[0] == {"inPlaylist": {"path": files.m3u.name}} for rule in rules
        )
        assert [rule[1:] for rule in rules].count([{"is": {"loved": True}}]) == 1
        assert [{"is": {"playcount": 0}}] in [rule[1:] for rule in rules]
        assert [
            {"gt": {"playcount": 0}},
            {"notInTheLast": {"lastplayed": 90}},
        ] in [rule[1:] for rule in rules]
        again = composer.compose(
            tmp_path, playlist_info, download_results, save_cover=False
        )
        assert not again.changed

    def test_partial_run_keeps_last_playlist_then_accepts_a_reorder(
        self,
        composer: PlaylistArtifactsService,
        playlist_info: PlaylistInfo,
        download_results: list[DownloadResult],
        tmp_path: Path,
    ) -> None:
        second = tmp_path / "Second.opus"
        second.write_bytes(b"audio")
        tracks = [
            *download_results,
            download_results[0].model_copy(update={"output_path": second}),
        ]
        original = composer.compose(tmp_path, playlist_info, tracks, save_cover=False)
        assert original.m3u is not None
        baseline = original.m3u.read_bytes()
        second.unlink()
        partial = composer.compose(tmp_path, playlist_info, tracks, save_cover=False)
        assert partial.preserved and partial.m3u == original.m3u
        assert not partial.changed
        assert original.m3u.read_bytes() == baseline
        second.write_bytes(b"audio")
        reordered = composer.compose(
            tmp_path, playlist_info, tracks[::-1], save_cover=False
        )
        assert reordered.changed == {original.m3u}
        assert original.m3u.read_bytes().index(b"Second.opus") < (
            original.m3u.read_bytes().index(b"01 - Song.opus")
        )
        # A complete source with fewer entries means an intentional removal.
        composer.compose(tmp_path, playlist_info, tracks[:1], save_cover=False)
        assert b"Second.opus" not in original.m3u.read_bytes()
        assert second.read_bytes() == b"audio"

    @patch("yubal.services.artifacts.write_m3u")
    @patch("yubal.services.artifacts.write_playlist_cover")
    def test_compose_generates_m3u_and_cover(
        self,
        mock_cover: MagicMock,
        mock_m3u: MagicMock,
        composer: PlaylistArtifactsService,
        playlist_info: PlaylistInfo,
        download_results: list[DownloadResult],
        tmp_path: Path,
    ) -> None:
        """Should generate both M3U and cover files."""
        mock_m3u.return_value = tmp_path / "_Playlists" / "Test Playlist.m3u"
        mock_cover.return_value = tmp_path / "_Playlists" / "Test Playlist.jpg"

        m3u_path, cover_path = composer.compose(
            tmp_path, playlist_info, download_results
        )

        assert m3u_path == tmp_path / "_Playlists" / "Test Playlist.m3u"
        assert cover_path == tmp_path / "_Playlists" / "Test Playlist.jpg"
        mock_m3u.assert_called_once()
        mock_cover.assert_called_once()

    @patch("yubal.services.artifacts.write_m3u")
    @patch("yubal.services.artifacts.write_playlist_cover")
    def test_compose_skips_m3u_when_disabled(
        self,
        mock_cover: MagicMock,
        mock_m3u: MagicMock,
        composer: PlaylistArtifactsService,
        playlist_info: PlaylistInfo,
        download_results: list[DownloadResult],
        tmp_path: Path,
    ) -> None:
        """Should skip M3U generation when disabled."""
        mock_cover.return_value = tmp_path / "_Playlists" / "Test Playlist.jpg"

        m3u_path, cover_path = composer.compose(
            tmp_path, playlist_info, download_results, generate_m3u=False
        )

        assert m3u_path is None
        assert cover_path is not None
        mock_m3u.assert_not_called()
        mock_cover.assert_called_once()

    @patch("yubal.services.artifacts.write_m3u")
    @patch("yubal.services.artifacts.write_playlist_cover")
    def test_compose_skips_cover_when_disabled(
        self,
        mock_cover: MagicMock,
        mock_m3u: MagicMock,
        composer: PlaylistArtifactsService,
        playlist_info: PlaylistInfo,
        download_results: list[DownloadResult],
        tmp_path: Path,
    ) -> None:
        """Should skip cover when disabled."""
        mock_m3u.return_value = tmp_path / "_Playlists" / "Test Playlist.m3u"

        m3u_path, cover_path = composer.compose(
            tmp_path, playlist_info, download_results, save_cover=False
        )

        assert m3u_path is not None
        assert cover_path is None
        mock_m3u.assert_called_once()
        mock_cover.assert_not_called()

    def test_album_art_in_single_album_folder_preserves_local_cover(
        self,
        composer: PlaylistArtifactsService,
        album_playlist_info: PlaylistInfo,
        download_results: list[DownloadResult],
        tmp_path: Path,
        mock_urlopen_response: Callable[..., MagicMock],
    ) -> None:
        cover = tmp_path / "Artist" / "2024 - Album" / "cover.jpg"
        with patch(
            "urllib.request.urlopen", return_value=mock_urlopen_response(b"art")
        ):
            first = composer.compose(tmp_path, album_playlist_info, download_results)
            assert first.m3u is None
            assert first.cover == cover
            assert first.changed == {cover}
            assert cover.read_bytes() == b"art"
            cover.write_bytes(b"my own art")
            again = composer.compose(tmp_path, album_playlist_info, download_results)
            assert again.cover == cover
            assert not again.changed
            assert cover.read_bytes() == b"my own art"
            assert not (tmp_path / "_Playlists").exists()

    @patch("yubal.services.artifacts.write_m3u")
    @patch("yubal.services.artifacts.write_playlist_cover")
    def test_compose_generates_m3u_for_album_when_not_skipping(
        self,
        mock_cover: MagicMock,
        mock_m3u: MagicMock,
        composer: PlaylistArtifactsService,
        album_playlist_info: PlaylistInfo,
        download_results: list[DownloadResult],
        tmp_path: Path,
    ) -> None:
        """Should generate M3U for album playlists when skip_album_m3u=False."""
        mock_m3u.return_value = tmp_path / "_Playlists" / "Test Album.m3u"
        mock_cover.return_value = tmp_path / "_Playlists" / "Test Album.jpg"

        m3u_path, _ = composer.compose(
            tmp_path,
            album_playlist_info,
            download_results,
            skip_album_m3u=False,
            save_cover=False,
        )

        assert m3u_path is not None
        mock_m3u.assert_called_once()

    def test_collect_tracks_filters_successful(
        self,
        composer: PlaylistArtifactsService,
        sample_track: TrackMetadata,
        tmp_path: Path,
    ) -> None:
        """Should only collect successful and skipped downloads."""
        track_path = tmp_path / "track.opus"
        track_path.touch()

        results = [
            DownloadResult(
                track=sample_track,
                status=DownloadStatus.SUCCESS,
                output_path=track_path,
            ),
            DownloadResult(
                track=sample_track,
                status=DownloadStatus.SKIPPED,
                output_path=track_path,
            ),
            DownloadResult(
                track=sample_track,
                status=DownloadStatus.FAILED,
                error="Test error",
            ),
        ]

        tracks = composer._collect_successful_tracks_for_playlist(results)

        # Should only include SUCCESS and SKIPPED (2 items)
        assert len(tracks) == 2

    def test_collect_tracks_excludes_missing_paths(
        self,
        composer: PlaylistArtifactsService,
        sample_track: TrackMetadata,
    ) -> None:
        """Should exclude results without output paths."""
        results = [
            DownloadResult(
                track=sample_track,
                status=DownloadStatus.SUCCESS,
                output_path=None,  # Missing path
            ),
        ]

        tracks = composer._collect_successful_tracks_for_playlist(results)

        assert len(tracks) == 0
