"""Authenticated local catalogue and scan coordination endpoints."""

import asyncio

from fastapi import APIRouter, HTTPException, Query
from yubal.services.library_index import LibraryIndex

from yubal_api.api.deps import ServicesDep, SettingsDep
from yubal_api.api.security import PrincipalDep
from yubal_api.services.library import (
    LibraryJournal,
    LibraryStatus,
    ScanBatch,
    ScanItem,
    ScanReport,
)

router = APIRouter(prefix="/library", tags=["library"])


def _journal(services: ServicesDep) -> LibraryJournal:
    if services.library is None:
        raise HTTPException(409, "Library import is disabled")
    return services.library


@router.get("/status")
def status(services: ServicesDep) -> LibraryStatus:
    """Check whether library import is enabled and whether changes are pending."""
    if not services.library:
        return LibraryStatus(enabled=False)
    return services.library.status()


@router.get("/stats")
def stats(settings: SettingsDep) -> dict[str, int]:
    """Return the last known counts from the index without scanning the disk."""
    return LibraryIndex(settings.library_index_path, settings.data).stats()


@router.get("/suggestions")
def suggestions(
    settings: SettingsDep,
    artist: str = Query(min_length=1, max_length=256),
    title: str = Query(min_length=1, max_length=256),
) -> list[dict[str, str]]:
    """Suggest up to ten similar titles by the same artist for manual review."""
    return LibraryIndex(settings.library_index_path, settings.data).suggestions(
        artist, title
    )


@router.post("/rescan", status_code=202)
def rescan(services: ServicesDep) -> LibraryStatus:
    """Queue an incremental scan. Returns 409 when library import is disabled."""
    _journal(services).enqueue(ScanItem(id=""))
    return status(services)


@router.get("/pending")
def pending(services: ServicesDep, principal: PrincipalDep) -> ScanBatch:
    """Read the next batch with the import key. Wait for `idle` before scanning."""
    if principal.role != "import":
        raise HTTPException(403, "Requires an import key")
    journal = _journal(services)
    if not services.job_store.idle:
        # SSE wakes on every progress event. Do not send track lists during writes.
        summary = journal.status()
        return ScanBatch(
            revision=summary.revision,
            pending=summary.pending,
            idle=False,
            status=summary.status,
            jobs=[],
            directories=[],
            incremental=False,
        )
    return journal.pending()


@router.post("/report")
async def report(
    data: ScanReport, services: ServicesDep, principal: PrincipalDep
) -> LibraryStatus:
    """Report a scan with the import key, using the revision returned by `pending`."""
    if principal.role != "import":
        raise HTTPException(403, "Requires an import key")
    try:
        updates = await asyncio.to_thread(_journal(services).report, data)
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc
    for job_id, state in updates.items():
        services.job_store.update_import(job_id, state)
    return status(services)
