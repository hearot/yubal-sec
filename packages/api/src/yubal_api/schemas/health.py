"""Health check schemas."""

from typing import Literal

from pydantic import BaseModel


class HealthResponse(BaseModel):
    """Health check response model."""

    status: Literal["healthy"]


class SecResponse(BaseModel):
    """What tells yubal-sec from the yubal it is a fork of."""

    ok: Literal[True] = True
    name: Literal["yubal-sec"] = "yubal-sec"
    version: str
    features: list[str] = [
        "library_changes",
        "job_retry",
        "smart_playlists",
        "library_stats",
        "library_import_status",
        "library_rescan",
        "scoped_keys",
    ]
