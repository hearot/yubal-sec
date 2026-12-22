from importlib.metadata import version

from fastapi import APIRouter

from yubal_api.schemas.health import HealthResponse, SecResponse

router = APIRouter()


@router.get("/health", tags=["health"])
async def health_check() -> HealthResponse:
    return HealthResponse(status="healthy")


@router.get(
    "/sec",
    tags=["health"],
    summary="Identify yubal-sec and discover supported features",
    description=(
        "Returns `ok`, `name`, the upstream package `version` and `features` "
        "without a login. Clients should use the feature list to detect support "
        "across fork revisions. Check `GET /api/library/status` to see whether "
        "library import is enabled."
    ),
)
async def is_sec() -> SecResponse:
    return SecResponse(version=version("yubal_api"))
