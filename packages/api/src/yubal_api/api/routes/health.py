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
    summary="Tell whether this is yubal-sec",
    description=(
        'Answers `{"ok": true}` on yubal-sec, with or without a login. '
        "The yubal it is a fork of has no such endpoint: clients that work "
        "with both ask here to know whether API keys exist at all."
    ),
)
async def is_sec() -> SecResponse:
    return SecResponse(version=version("yubal_api"))
