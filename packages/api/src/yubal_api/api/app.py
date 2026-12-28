"""FastAPI application factory and configuration."""

import asyncio
import logging
import mimetypes
import re
import uuid
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from datetime import datetime
from importlib.metadata import version
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.openapi.docs import get_redoc_html, get_swagger_ui_html
from fastapi.openapi.utils import get_openapi
from fastapi.responses import JSONResponse
from pydantic import TypeAdapter
from rich.console import Console
from rich.logging import RichHandler
from sqlalchemy import Engine
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.middleware.trustedhost import TrustedHostMiddleware
from starlette.responses import HTMLResponse, Response
from starlette.staticfiles import StaticFiles
from starlette.types import Scope

from yubal_api.api.container import Services
from yubal_api.api.exceptions import register_exception_handlers
from yubal_api.api.routes import (
    auth,
    cookies,
    health,
    info,
    jobs,
    library,
    logs,
    scheduler,
    subscriptions,
)
from yubal_api.api.security import (
    EXTENSION_ORIGIN_REGEX,
    OriginGuardMiddleware,
    PrivateHostMiddleware,
    require_auth,
)
from yubal_api.db import SubscriptionRepository, create_db_engine
from yubal_api.db.migrate import run_migrations
from yubal_api.schemas.jobs import (
    ClearedEvent,
    CreatedEvent,
    DeletedEvent,
    SnapshotEvent,
    UpdatedEvent,
)
from yubal_api.schemas.logs import LogEntry
from yubal_api.services.auth_service import AuthService
from yubal_api.services.job_event_bus import JobEventBus
from yubal_api.services.job_executor import JobExecutor
from yubal_api.services.job_store import JobStore
from yubal_api.services.library import LibraryJournal
from yubal_api.services.log_buffer import BufferHandler, LogBuffer
from yubal_api.services.playlist_info_service import PlaylistInfoService
from yubal_api.services.scheduler import Scheduler
from yubal_api.services.shutdown_coordinator import ShutdownCoordinator
from yubal_api.services.subscription_service import SubscriptionService
from yubal_api.settings import get_settings

# Global reference for shutdown suppression
_rich_console: Console | None = None


def setup_logging() -> None:
    """Configure logging with Rich handler for all loggers including uvicorn."""
    global _rich_console

    settings = get_settings()
    console = Console(force_terminal=True)
    _rich_console = console  # Store for shutdown suppression

    # No markup: messages carry titles from YouTube, and one with "[/b]" in it
    # would make Rich raise out of the logging call itself.
    handler = RichHandler(console=console, rich_tracebacks=True, show_path=False)
    handler.setFormatter(logging.Formatter("%(name)s - %(message)s", datefmt="[%X]"))

    # Configure root logger
    logging.root.handlers = [handler]
    logging.root.setLevel(settings.log_level)

    # Configure uvicorn loggers to use Rich
    for name in ("uvicorn", "uvicorn.error", "uvicorn.access"):
        uvicorn_logger = logging.getLogger(name)
        uvicorn_logger.handlers = [handler]
        uvicorn_logger.propagate = False


def setup_log_streaming(log_buffer: LogBuffer) -> None:
    """Attach buffer handler to capture logs for SSE streaming."""
    buffer_handler = BufferHandler(log_buffer)
    buffer_handler.setLevel(logging.INFO)
    logging.getLogger("yubal").addHandler(buffer_handler)
    logging.getLogger("yubal_api").addHandler(buffer_handler)


def suppress_logging() -> None:
    """Suppress most logging output during shutdown.

    Keeps ERROR level visible but suppresses INFO/WARNING to prevent
    routine messages from appearing after the shell prompt returns.
    """
    # Keep errors visible, suppress INFO/WARNING
    for handler in logging.root.handlers:
        handler.setLevel(logging.ERROR)

    # Also suppress uvicorn loggers
    for name in ("uvicorn", "uvicorn.error", "uvicorn.access"):
        for handler in logging.getLogger(name).handlers:
            handler.setLevel(logging.ERROR)

    # Quiet the Rich console
    if _rich_console:
        _rich_console.quiet = True


setup_logging()
logger = logging.getLogger(__name__)


def create_auth_service(engine: Engine) -> AuthService:
    """Create the authentication service, and say how the server is guarded."""
    settings = get_settings()
    auth = AuthService(
        engine,
        enabled=settings.auth,
        password=settings.load_auth_password(),
        static_keys=settings.load_api_keys(),
        scoped_keys=settings.load_scoped_keys(),
    )
    if not auth.enabled:
        logger.warning(
            "Authentication is OFF (YUBAL_AUTH=off): anyone who can reach "
            "this server can use it. Keep it on a network you trust."
        )
        if not get_settings().allowed_hosts:
            logger.warning(
                "It answers to IP addresses and local names only. Set "
                "YUBAL_ALLOWED_HOSTS to reach it under another name."
            )
    elif not auth.configured:
        logger.warning(
            "No password and no API key configured: the API will answer "
            "nobody. Set YUBAL_AUTH_PASSWORD (or YUBAL_AUTH_PASSWORD_FILE) to "
            "log in, or YUBAL_AUTH=off to run without authentication."
        )
    elif not auth.password_configured:
        logger.warning(
            "No password configured: the web interface cannot be used, only "
            "API keys. Set YUBAL_AUTH_PASSWORD or YUBAL_AUTH_PASSWORD_FILE."
        )
    return auth


def create_services(repository: SubscriptionRepository) -> Services:
    """Create all application services with proper dependency wiring.

    Args:
        repository: Repository for subscription database operations.

    Returns:
        Services container with all application services.
    """
    settings = get_settings()

    # Create event bus and log buffer
    job_event_bus = JobEventBus()
    log_buffer = LogBuffer()

    # Attach log streaming before services start logging
    setup_log_streaming(log_buffer)

    # Create shutdown coordinator
    shutdown_coordinator = ShutdownCoordinator()

    # Create job management services
    job_store = JobStore(
        clock=lambda: datetime.now(settings.timezone),
        id_generator=lambda: str(uuid.uuid4()),
        event_bus=job_event_bus,
    )

    # Create subscription service (the cookies file may be uploaded later)
    playlist_info = PlaylistInfoService(cookies_path=settings.cookies_file)
    subscription_service = SubscriptionService(
        repository=repository,
        playlist_info=playlist_info,
    )

    journal = (
        LibraryJournal(settings.config / "library-import.sqlite")
        if settings.library_import_enabled
        else None
    )
    if journal:
        journal.recover()
    job_executor = JobExecutor(
        library=journal,
        index_path=settings.library_index_path,
        playlists_dir=settings.playlists_dir,
        word_synced_lyrics=settings.word_synced_lyrics,
        job_store=job_store,
        base_path=settings.data,
        audio_format=settings.audio_format,
        audio_quality=int(settings.audio_quality),
        cookies_path=settings.cookies_file,
        fetch_lyrics=settings.fetch_lyrics,
        ytmusic_lyrics_fallback=settings.ytmusic_lyrics_fallback,
        apply_replaygain=settings.replaygain,
        ascii_filenames=settings.ascii_filenames,
        download_ugc=settings.download_ugc,
        subscription_service=subscription_service,
        cache_path=settings.cache_path,
        job_timeout=settings.job_timeout_seconds,
    )

    # Create scheduler
    scheduler_service = Scheduler(
        subscription_service=subscription_service,
        job_executor=job_executor,
        settings=settings,
    )

    # Wire up coordinator with executor
    shutdown_coordinator.set_job_executor(job_executor)

    return Services(
        library=journal,
        job_store=job_store,
        job_executor=job_executor,
        shutdown_coordinator=shutdown_coordinator,
        subscription_service=subscription_service,
        scheduler=scheduler_service,
        job_event_bus=job_event_bus,
        log_buffer=log_buffer,
    )


def create_api_router() -> APIRouter:
    """Create the API router with all routes under /api prefix."""
    base_path = get_settings().base_path
    api_router = APIRouter(prefix=f"{base_path}/api")

    # Open to everyone: liveness, and what it takes to get in
    api_router.include_router(health.router)
    api_router.include_router(auth.public_router)

    # Everything else needs a session or an API key
    protected = APIRouter(dependencies=[Depends(require_auth)])
    protected.include_router(auth.router)
    protected.include_router(auth.keys_router)
    protected.include_router(info.router)
    protected.include_router(jobs.router)
    protected.include_router(library.router)
    protected.include_router(logs.router)
    protected.include_router(cookies.router)
    protected.include_router(subscriptions.router)
    protected.include_router(scheduler.router)
    api_router.include_router(protected)
    return api_router


def create_docs_router(app: FastAPI) -> APIRouter:
    """Serve the API documentation to whoever may use the API."""
    base_path = get_settings().base_path
    openapi_url = f"{base_path}/openapi.json"
    router = APIRouter(dependencies=[Depends(require_auth)], include_in_schema=False)

    @router.get(openapi_url)
    def openapi(request: Request) -> JSONResponse:
        return JSONResponse(request.app.openapi())

    @router.get(f"{base_path}/docs")
    def swagger_ui() -> HTMLResponse:
        return get_swagger_ui_html(openapi_url=openapi_url, title=app.title)

    @router.get(f"{base_path}/redoc")
    def redoc() -> HTMLResponse:
        return get_redoc_html(openapi_url=openapi_url, title=app.title)

    return router


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncGenerator[None, None]:
    """Application lifespan handler for startup/shutdown."""
    settings = get_settings()
    logger.info("Starting application...")

    # Run database migrations (in thread to avoid blocking event loop)
    await asyncio.to_thread(run_migrations)
    logger.info("Database migrations complete")

    # Create database engine
    db_path = settings.db_path
    engine = create_db_engine(db_path)
    app.state.auth = await asyncio.to_thread(create_auth_service, engine)

    # Create services with database repository
    repository = SubscriptionRepository(engine)
    services = create_services(repository)
    app.state.services = services
    logger.info("Services initialized")

    # Start scheduler
    services.scheduler.start()

    yield

    # Shutdown sequence
    # Stop scheduler first
    await services.scheduler.stop()

    # Cancel any running jobs
    services.shutdown_coordinator.begin_shutdown()

    # Suppress logging to prevent post-prompt messages
    suppress_logging()

    # Downloads own their staging directories. A shared library or temp folder
    # can also contain unrelated files that this process must never remove.
    engine.dispose()

    services.close()


def custom_openapi(app: FastAPI) -> dict[str, Any]:
    """Generate OpenAPI schema with SSE event types included.

    SSE event schemas aren't auto-discovered by FastAPI since they're
    returned via StreamingResponse. This function injects them into
    the OpenAPI schema so TypeScript types are generated.
    """
    if app.openapi_schema:
        return app.openapi_schema

    schema = get_openapi(
        title=app.title,
        version=app.version,
        description=app.description,
        routes=app.routes,
    )

    # Inject SSE event schemas (not auto-discovered due to StreamingResponse)
    sse_models = [
        # Jobs SSE events
        (SnapshotEvent, "SnapshotEvent"),
        (CreatedEvent, "CreatedEvent"),
        (UpdatedEvent, "UpdatedEvent"),
        (DeletedEvent, "DeletedEvent"),
        (ClearedEvent, "ClearedEvent"),
        # Logs SSE event
        (LogEntry, "LogEntry"),
    ]
    for model, name in sse_models:
        json_schema = TypeAdapter(model).json_schema(
            ref_template="#/components/schemas/{model}"
        )
        defs = json_schema.pop("$defs", {})
        schema["components"]["schemas"].update(defs)
        schema["components"]["schemas"][name] = json_schema

    # Define SSE endpoint response schemas
    base_path = get_settings().base_path
    sse_endpoints = {
        f"{base_path}/api/jobs/sse": {
            "schema": {
                "oneOf": [
                    {"$ref": "#/components/schemas/SnapshotEvent"},
                    {"$ref": "#/components/schemas/CreatedEvent"},
                    {"$ref": "#/components/schemas/UpdatedEvent"},
                    {"$ref": "#/components/schemas/DeletedEvent"},
                    {"$ref": "#/components/schemas/ClearedEvent"},
                ]
            },
        },
        f"{base_path}/api/logs/sse": {
            "schema": {"$ref": "#/components/schemas/LogEntry"},
        },
    }

    # Inject response schemas into SSE endpoints
    for path, config in sse_endpoints.items():
        if path in schema["paths"]:
            schema["paths"][path]["get"]["responses"]["200"]["content"] = {
                "text/event-stream": {
                    "schema": config["schema"],
                }
            }

    app.openapi_schema = schema
    return schema


class YubalFastAPI(FastAPI):
    """FastAPI app with custom OpenAPI schema including SSE event types."""

    def openapi(self) -> dict[str, Any]:
        return custom_openapi(self)


class SPAStaticFiles(StaticFiles):
    """SPA static files with base path injection into index.html."""

    def __init__(
        self, *, base_path: str = "", directory: Path | str, **kwargs: Any
    ) -> None:
        super().__init__(directory=directory, **kwargs)
        self._base_path = base_path
        self._dir = Path(directory)
        self._cached_index: str | None = None

    def _get_index_html(self) -> str:
        """Get index.html content with base path injected (cached)."""
        if self._cached_index is None:
            html = (self._dir / "index.html").read_text(encoding="utf-8")
            base_href = f"{self._base_path}/" if self._base_path else "/"
            html = re.sub(
                r'<base\s+href="/"\s*/?>',
                f'<base href="{base_href}">',
                html,
                count=1,
            )
            self._cached_index = html
        return self._cached_index

    async def get_response(self, path: str, scope: Scope) -> Response:
        """Serve static files, falling back to index.html for SPA routes."""
        if path == "." or path == "index.html":
            return HTMLResponse(self._get_index_html())
        try:
            return await super().get_response(path, scope)
        except StarletteHTTPException as ex:
            # Unknown API paths must stay a 404: answering them with the SPA
            # shell (200, text/html) hides typos and stale clients behind
            # confusing JSON parse errors.
            is_api_path = path == "api" or path.replace("\\", "/").startswith("api/")
            if ex.status_code == 404 and not is_api_path:
                return HTMLResponse(self._get_index_html())
            raise


def create_app() -> FastAPI:
    """Create and configure the main FastAPI application."""
    settings = get_settings()
    base_path = settings.base_path

    app = YubalFastAPI(
        title="yubal",
        description="YouTube Music Downloader API",
        version=version("yubal_api"),
        lifespan=lifespan,
        debug=settings.debug,
        # Served by create_docs_router, behind the login like the API itself
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
    )

    # Register exception handlers
    register_exception_handlers(app)

    # Who may call the API from a browser: the web interface (same origin,
    # needs no CORS), browser extensions, and the websites of
    # YUBAL_CORS_ORIGINS. CORS tells browsers so; OriginGuardMiddleware
    # enforces it, since CORS alone only hides the answers, and does not stop
    # the requests of other sites from being carried out.
    #
    # Credentials stay disallowed: no other site gets to send the session
    # cookie. Extensions and other programs authenticate with an API key.
    allow_all = "*" in settings.cors_origins
    app.add_middleware(
        CORSMiddleware,  # type: ignore[arg-type]
        allow_origins=["*"] if allow_all else settings.cors_origins,
        allow_origin_regex=None if allow_all else EXTENSION_ORIGIN_REGEX,
        allow_credentials=False,
        allow_methods=["*"],
        allow_headers=["*"],
    )
    app.add_middleware(
        OriginGuardMiddleware,  # type: ignore[arg-type]
        allowed_origins=settings.cors_origins,
        api_prefix=f"{base_path}/api",
    )
    if settings.allowed_hosts:
        app.add_middleware(
            TrustedHostMiddleware,  # type: ignore[arg-type]
            allowed_hosts=[
                *settings.allowed_hosts,
                # Never names an attacker controls: health checks use them
                "localhost",
                "127.0.0.1",
                "[::1]",
            ],
        )
    elif not settings.auth:
        # Nothing else would stop a website that points its own name here
        app.add_middleware(PrivateHostMiddleware)  # type: ignore[arg-type]

    # API routes under /api prefix, and their documentation
    app.include_router(create_api_router())
    app.include_router(create_docs_router(app))

    # Static files from YUBAL_ROOT/web/dist
    # Fix MIME types for Windows (registry defaults .js to text/plain)
    mimetypes.add_type("application/javascript", ".js")
    mimetypes.add_type("text/css", ".css")

    web_build = settings.root / "web" / "dist"
    if web_build.exists():
        mount_path = f"{base_path}/" if base_path else "/"
        app.mount(
            mount_path,
            SPAStaticFiles(base_path=base_path, directory=web_build, html=True),
            name="spa",
        )

    return app


# Create app instance for uvicorn
app = create_app()
