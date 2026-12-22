"""Download and index behavior observed through the library API."""

from pathlib import Path

from test_download_service import MockDownloader
from yubal.config import DownloadConfig
from yubal.models.track import TrackMetadata
from yubal.services.download_service import DownloadService
from yubal.services.library_index import LibraryIndex


def test_index_reuses_ids_across_renames_and_detects_missing_files(
    tmp_path: Path,
) -> None:
    db = tmp_path / "index.sqlite"
    config = DownloadConfig(base_path=tmp_path, index_path=db, fetch_lyrics=False)
    downloader = MockDownloader()
    song = TrackMetadata(
        source_video_id="a",
        title="First",
        artists=["A"],
        album="Album",
        album_artists=["A"],
    )
    result = DownloadService(config, downloader).download_track(song)
    renamed = song.model_copy(update={"title": "New name"})
    service = DownloadService(config, downloader)
    assert service.download_track(renamed).output_path == result.output_path
    assert len(downloader.downloads) == 1
    assert result.output_path is not None
    result.output_path.unlink()
    assert service.download_track(renamed).output_path != result.output_path
    assert LibraryIndex(db, tmp_path).stats()["tracks"] == 1
    assert len(downloader.downloads) == 2


def test_replaced_audio_is_not_reused_for_a_renamed_song(tmp_path: Path) -> None:
    service = DownloadService(
        DownloadConfig(
            base_path=tmp_path, index_path=tmp_path / "index.sqlite", fetch_lyrics=False
        ),
        MockDownloader(),
    )
    song = TrackMetadata(
        source_video_id="a",
        title="First",
        artists=["A"],
        album="X",
        album_artists=["A"],
    )
    result = service.download_track(song)
    assert result.output_path is not None
    result.output_path.write_bytes(b"manual replacement")
    next_song = service.download_track(song.model_copy(update={"title": "Second"}))
    assert next_song.output_path != result.output_path
    assert result.output_path.read_bytes() == b"manual replacement"
