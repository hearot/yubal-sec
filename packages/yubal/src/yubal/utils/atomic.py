"""Publish complete library sidecars without touching identical files."""

import logging
import os
import sys
from pathlib import Path
from tempfile import NamedTemporaryFile

logger = logging.getLogger(__name__)


def publish_new_file(staged: Path, destination: Path) -> None:
    """Atomically publish a regular file, failing if the target already exists.

    Stage on the destination volume. Callers must clean up their staging area
    because publication by hard link leaves the original name in place.
    """
    if staged.is_symlink() or not staged.is_file():
        raise OSError("Expected a regular staged file")
    if os.name == "nt":
        staged.rename(destination)  # Windows refuses to replace a file.
        return
    try:
        os.link(staged, destination)
    except FileExistsError:
        raise
    except OSError:
        # Some network mounts support no-replace renames but not hard links.
        # Plain POSIX rename can overwrite files created during the download.
        if sys.platform != "linux":
            raise
        import ctypes

        rename = getattr(ctypes.CDLL(None, use_errno=True), "renameat2", None)
        if rename is None:
            raise
        at_fdcwd, rename_noreplace = -100, 1
        if (
            rename(
                at_fdcwd,
                os.fsencode(staged),
                at_fdcwd,
                os.fsencode(destination),
                rename_noreplace,
            )
            != 0
        ):
            error = ctypes.get_errno()
            raise OSError(error, os.strerror(error), destination) from None


def write_if_changed(path: Path, data: bytes, *, overwrite: bool = True) -> bool:
    """Return whether a complete, readable file was published."""
    if path.is_symlink():
        raise ValueError("Refusing to overwrite a linked file")
    if path.exists() and (
        not overwrite
        or (path.stat().st_size == len(data) and path.read_bytes() == data)
    ):
        return False

    path.parent.mkdir(parents=True, exist_ok=True)
    stream = NamedTemporaryFile(
        dir=path.parent, prefix=".yubal-", suffix=".tmp", delete=False
    )
    temporary = Path(stream.name)
    try:
        with stream:
            stream.write(data)
        temporary.chmod(0o644)
        if overwrite:
            os.replace(temporary, path)
        else:
            try:
                publish_new_file(temporary, path)
            except FileExistsError:
                return False
            except OSError:
                logger.warning(
                    "Cannot publish sidecar without overwrite", exc_info=True
                )
                return False
        return True
    finally:
        temporary.unlink(missing_ok=True)
