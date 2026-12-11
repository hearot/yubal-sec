"""Login, logout and API key management."""

from uuid import UUID

from fastapi import APIRouter, Depends, Request, Response, status

from yubal_api.api.exceptions import (
    ApiKeyNotFoundError,
    AuthDisabledError,
    InvalidApiKeyError,
    InvalidCredentialsError,
    TooManyAttemptsError,
)
from yubal_api.api.security import (
    SESSION_COOKIE,
    AuthServiceDep,
    identify,
    require_auth,
    require_session,
)
from yubal_api.db.auth import ApiKey
from yubal_api.schemas.auth import (
    ApiKeyCreated,
    ApiKeyCreateRequest,
    ApiKeyInfo,
    ApiKeyList,
    AuthStatus,
    LoginRequest,
)
from yubal_api.services.auth_service import (
    SESSION_MAX_AGE,
    InvalidCredentials,
    TooManyAttempts,
)
from yubal_api.settings import get_settings

# Reachable without credentials: how else would one get them
public_router = APIRouter(prefix="/auth", tags=["auth"])
# For whoever is in
router = APIRouter(prefix="/auth", tags=["auth"], dependencies=[Depends(require_auth)])
# For a person logged in with the password only
keys_router = APIRouter(
    prefix="/auth/keys", tags=["auth"], dependencies=[Depends(require_session)]
)


def _cookie_path() -> str:
    return get_settings().base_path or "/"


def _key_info(key: ApiKey) -> ApiKeyInfo:
    return ApiKeyInfo(
        id=key.id,
        name=key.name,
        prefix=key.prefix,
        created_at=key.created_at,
        last_used_at=key.last_used_at,
    )


@public_router.get("/status")
def auth_status(request: Request, auth: AuthServiceDep) -> AuthStatus:
    """Tell a client whether it is in, and if not, what it needs.

    Never an error: clients ask this to decide what to show.
    """
    method = None
    if auth.enabled:
        try:
            principal = identify(request, auth)
        except InvalidApiKeyError:
            principal = None
        if principal is not None and principal.kind != "anonymous":
            method = principal.kind
    return AuthStatus(
        auth_enabled=auth.enabled,
        password_configured=auth.password_configured,
        authenticated=method is not None or not auth.enabled,
        method=method,
    )


@public_router.post("/login", status_code=status.HTTP_204_NO_CONTENT)
def login(
    body: LoginRequest, request: Request, response: Response, auth: AuthServiceDep
) -> None:
    """Log in with the password. The session comes back as a cookie."""
    if not auth.enabled:
        raise AuthDisabledError

    client = request.client.host if request.client else "unknown"
    try:
        token = auth.login(body.password, client, request.headers.get("user-agent"))
    except TooManyAttempts as e:
        raise TooManyAttemptsError(e.retry_after) from e
    except InvalidCredentials as e:
        raise InvalidCredentialsError from e

    response.set_cookie(
        SESSION_COOKIE,
        token,
        max_age=int(SESSION_MAX_AGE.total_seconds()),
        path=_cookie_path(),
        # Never readable by scripts, never sent along requests of other sites
        httponly=True,
        samesite="strict",
        secure=request.url.scheme == "https",
    )


@public_router.post("/logout", status_code=status.HTTP_204_NO_CONTENT)
def logout(request: Request, response: Response, auth: AuthServiceDep) -> None:
    """Close the session of this browser. Fine to call when not logged in."""
    token = request.cookies.get(SESSION_COOKIE)
    if token:
        auth.logout(token)
    response.delete_cookie(SESSION_COOKIE, path=_cookie_path())


@router.post("/logout-everywhere", status_code=status.HTTP_204_NO_CONTENT)
def logout_everywhere(
    response: Response,
    auth: AuthServiceDep,
    _: None = Depends(require_session),
) -> None:
    """Close every session, this one included."""
    auth.logout_everywhere()
    response.delete_cookie(SESSION_COOKIE, path=_cookie_path())


@keys_router.get("")
def list_api_keys(auth: AuthServiceDep) -> ApiKeyList:
    """List the API keys. The keys themselves are not kept, so not shown."""
    return ApiKeyList(
        items=[_key_info(key) for key in auth.list_keys()],
        configured_keys=auth.static_key_count,
    )


@keys_router.post("", status_code=status.HTTP_201_CREATED)
def create_api_key(body: ApiKeyCreateRequest, auth: AuthServiceDep) -> ApiKeyCreated:
    """Create an API key. This answer is the only place it ever appears."""
    row, key = auth.create_key(body.name)
    return ApiKeyCreated(**_key_info(row).model_dump(), key=key)


@keys_router.delete("/{key_id}", status_code=status.HTTP_204_NO_CONTENT)
def revoke_api_key(key_id: UUID, auth: AuthServiceDep) -> None:
    """Revoke an API key: the programs using it are locked out at once."""
    if not auth.revoke_key(key_id):
        raise ApiKeyNotFoundError
