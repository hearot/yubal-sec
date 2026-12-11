"""Custom exceptions and error handlers for the API.

All API errors use a consistent response format:
{
    "error": "error_code",
    "message": "Human-readable description",
    ...additional context fields
}
"""

from typing import Any
from uuid import UUID

from fastapi import FastAPI, Request, status
from fastapi.responses import JSONResponse
from pydantic import BaseModel


class ErrorResponse(BaseModel):
    """Standard error response format."""

    error: str
    message: str


# -- Base Exceptions --


class APIError(Exception):
    """Base exception for API errors.

    Subclasses should define:
    - status_code: HTTP status code
    - error_code: Machine-readable error identifier
    """

    status_code: int = status.HTTP_500_INTERNAL_SERVER_ERROR
    error_code: str = "internal_error"
    headers: dict[str, str] | None = None

    def __init__(self, message: str) -> None:
        self.message = message
        super().__init__(message)


# -- Job Exceptions --


class JobNotFoundError(APIError):
    """Raised when a job is not found."""

    status_code = status.HTTP_404_NOT_FOUND
    error_code = "job_not_found"

    def __init__(self, job_id: str) -> None:
        self.job_id = job_id
        super().__init__(f"Job {job_id} not found")


class JobConflictError(APIError):
    """Raised when a job operation conflicts with existing state."""

    status_code = status.HTTP_409_CONFLICT
    error_code = "job_conflict"

    def __init__(self, message: str, job_id: str | None = None) -> None:
        self.job_id = job_id
        super().__init__(message)


class QueueFullError(APIError):
    """Raised when the job queue is at capacity."""

    status_code = status.HTTP_409_CONFLICT
    error_code = "queue_full"

    def __init__(self) -> None:
        super().__init__("Job queue is full. Wait for existing jobs to complete.")


# -- Subscription Exceptions --


class SubscriptionNotFoundError(APIError):
    """Raised when a subscription is not found."""

    status_code = status.HTTP_404_NOT_FOUND
    error_code = "subscription_not_found"

    def __init__(self, subscription_id: UUID) -> None:
        self.subscription_id = subscription_id
        super().__init__(f"Subscription {subscription_id} not found")


class SubscriptionConflictError(APIError):
    """Raised when a subscription operation conflicts with existing state."""

    status_code = status.HTTP_409_CONFLICT
    error_code = "subscription_conflict"

    def __init__(self, message: str, subscription_id: UUID | None = None) -> None:
        self.subscription_id = subscription_id
        super().__init__(message)


class MetadataFetchError(APIError):
    """Raised when metadata fetching fails unexpectedly."""

    status_code = status.HTTP_502_BAD_GATEWAY
    error_code = "metadata_fetch_failed"

    def __init__(self, message: str, upstream_error: str | None = None) -> None:
        self.upstream_error = upstream_error
        super().__init__(message)


# -- Sync Operation Exceptions --


class DownloadError(APIError):
    """Raised when a download operation fails."""

    status_code = status.HTTP_502_BAD_GATEWAY
    error_code = "download_failed"


class CookieValidationError(APIError):
    """Raised when cookie file validation fails."""

    status_code = status.HTTP_400_BAD_REQUEST
    error_code = "invalid_cookies"


# -- Authentication Exceptions --
#
# "authentication_required" (above, from the core library) is about YouTube
# wanting cookies. These are about who may use yubal itself: clients tell them
# apart by the error code.


class LoginRequiredError(APIError):
    """Raised when a request carries no session and no API key."""

    status_code = status.HTTP_401_UNAUTHORIZED
    error_code = "login_required"

    def __init__(self) -> None:
        self.headers = {"WWW-Authenticate": "Bearer"}
        super().__init__("Log in or send an API key to use this server.")


class InvalidApiKeyError(APIError):
    """Raised when the API key of a request is not valid."""

    status_code = status.HTTP_401_UNAUTHORIZED
    error_code = "invalid_api_key"

    def __init__(self) -> None:
        self.headers = {"WWW-Authenticate": 'Bearer error="invalid_token"'}
        super().__init__("This API key is not valid. It may have been revoked.")


class InvalidCredentialsError(APIError):
    """Raised when the password is wrong."""

    status_code = status.HTTP_401_UNAUTHORIZED
    error_code = "invalid_credentials"

    def __init__(self) -> None:
        super().__init__("Wrong password.")


class TooManyAttemptsError(APIError):
    """Raised when logins are being throttled."""

    status_code = status.HTTP_429_TOO_MANY_REQUESTS
    error_code = "too_many_attempts"

    def __init__(self, retry_after: int) -> None:
        self.retry_after = retry_after
        self.headers = {"Retry-After": str(retry_after)}
        super().__init__(f"Too many attempts. Try again in {retry_after} seconds.")


class SessionRequiredError(APIError):
    """Raised when an API key is used for what only a logged-in person may do."""

    status_code = status.HTTP_403_FORBIDDEN
    error_code = "session_required"

    def __init__(self) -> None:
        super().__init__("API keys are managed from the web interface, logged in.")


class AuthDisabledError(APIError):
    """Raised when logins and keys are used while authentication is off."""

    status_code = status.HTTP_409_CONFLICT
    error_code = "auth_disabled"

    def __init__(self) -> None:
        super().__init__("Authentication is turned off on this server.")


class ApiKeyNotFoundError(APIError):
    """Raised when an API key to revoke does not exist."""

    status_code = status.HTTP_404_NOT_FOUND
    error_code = "api_key_not_found"

    def __init__(self) -> None:
        super().__init__("No such API key.")


# -- Exception Handlers --


def register_exception_handlers(app: FastAPI) -> None:
    """Register custom exception handlers on the FastAPI app."""
    from yubal import (
        AuthenticationRequiredError,
        PlaylistNotFoundError,
        PlaylistParseError,
        TrackNotFoundError,
        TrackParseError,
        UnsupportedPlaylistError,
        UpstreamAPIError,
    )

    # Map yubal core exceptions to HTTP responses
    _CORE_EXCEPTION_MAP: dict[type[Exception], tuple[int, str]] = {
        PlaylistNotFoundError: (404, "playlist_not_found"),
        TrackNotFoundError: (404, "track_not_found"),
        AuthenticationRequiredError: (401, "authentication_required"),
        PlaylistParseError: (422, "playlist_parse_error"),
        TrackParseError: (422, "track_parse_error"),
        UnsupportedPlaylistError: (422, "unsupported_playlist"),
        UpstreamAPIError: (502, "upstream_api_error"),
    }

    for exc_class, (status_code, error_code) in _CORE_EXCEPTION_MAP.items():

        def _make_handler(sc: int, ec: str) -> Any:
            async def handler(request: Request, exc: Exception) -> JSONResponse:
                return JSONResponse(
                    status_code=sc,
                    content={"error": ec, "message": str(exc)},
                )

            return handler

        app.exception_handler(exc_class)(_make_handler(status_code, error_code))

    @app.exception_handler(APIError)
    async def api_error_handler(request: Request, exc: APIError) -> JSONResponse:
        """Generic handler for all APIError subclasses."""
        content: dict[str, str | int | None] = {
            "error": exc.error_code,
            "message": exc.message,
        }
        retry_after = getattr(exc, "retry_after", None)
        if retry_after is not None:
            content["retry_after"] = int(retry_after)

        # Add context fields if present on the exception
        for field in ("job_id", "subscription_id", "upstream_error"):
            value = getattr(exc, field, None)
            if value is not None:
                content[field] = str(value)

        return JSONResponse(
            status_code=exc.status_code, content=content, headers=exc.headers
        )
