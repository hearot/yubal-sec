"""Who may call the API, and from where.

Two independent checks:

* ``require_auth`` asks every request for a session cookie (people) or an API
  key (programs), unless authentication is turned off.
* ``OriginGuardMiddleware`` refuses requests that a website makes from the
  visitor's browser. It works with and without authentication: with it, it
  is what stops other sites from riding the session cookie (CSRF); without
  it, it is what stops any page the user visits from driving a yubal that
  only their browser can reach.
"""

import asyncio
import ipaddress
import json
import time
from typing import Annotated
from urllib.parse import urlsplit

from fastapi import Depends, HTTPException, Request
from starlette.datastructures import Headers
from starlette.types import ASGIApp, Receive, Scope, Send

from yubal_api.api.exceptions import (
    InvalidApiKeyError,
    LoginRequiredError,
    SessionRequiredError,
)
from yubal_api.services.auth_service import ANONYMOUS, AuthService, Principal

SESSION_COOKIE = "yubal_session"

# Requests of browser extensions come from these. The user installed them and
# pointed them at this server; they are not websites.
EXTENSION_SCHEMES = ("chrome-extension", "moz-extension", "safari-web-extension")
EXTENSION_ORIGIN_REGEX = rf"^({'|'.join(EXTENSION_SCHEMES)})://.*$"


def get_auth_service(request: Request) -> AuthService:
    """Get the authentication service from the app state."""
    auth = getattr(request.app.state, "auth", None)
    if auth is None:
        raise RuntimeError("Authentication not initialized. Is the app running?")
    return auth


AuthServiceDep = Annotated[AuthService, Depends(get_auth_service)]


def api_key_of(request: Request) -> str | None:
    """The API key a request carries, if any.

    ``Authorization: Bearer`` is the usual place. ``X-API-Key`` is for
    clients whose ``Authorization`` header is taken, by the basic
    authentication of a reverse proxy for instance.
    """
    key = request.headers.get("x-api-key")
    if key:
        return key.strip()
    scheme, _, credentials = request.headers.get("authorization", "").partition(" ")
    if scheme.lower() == "bearer" and credentials.strip():
        return credentials.strip()
    return None


def identify(request: Request, auth: AuthService) -> Principal | None:
    """Work out who a request comes from, or None if it does not say.

    Raises:
        InvalidApiKeyError: The request carries an API key that is not valid.
            A session cookie sent along does not make up for it: the client
            should learn that its key is wrong.
    """
    key = api_key_of(request)
    if key is not None:
        principal = auth.authenticate_key(key)
        if principal is None:
            raise InvalidApiKeyError
        return principal
    token = request.cookies.get(SESSION_COOKIE)
    if token:
        return auth.authenticate_session(token)
    return None


_SHARED_ROUTES = {
    ("GET", "jobs"),
    ("GET", "jobs/sse"),
    ("GET", "library/status"),
    ("POST", "library/rescan"),
}
_SCOPED_ROUTES = {
    "import": _SHARED_ROUTES
    | {
        ("GET", "library/pending"),
        ("POST", "library/report"),
    },
    "bot": _SHARED_ROUTES
    | {
        ("GET", "info"),
        ("GET", "library/stats"),
        ("POST", "jobs"),
        ("DELETE", "jobs"),
        ("POST", "jobs/{job_id}/cancel"),
        ("POST", "jobs/{job_id}/retry"),
        ("GET", "subscriptions"),
        ("POST", "subscriptions"),
        ("POST", "subscriptions/sync"),
        ("POST", "subscriptions/{subscription_id}/sync"),
        ("PATCH", "subscriptions/{subscription_id}"),
        ("DELETE", "subscriptions/{subscription_id}"),
    },
}


def _permits(role: str, request: Request) -> bool:
    # Use the matched route template so identifiers never affect authorization.
    # Unknown routes, including new operations on existing resources, fail closed.
    template = request.scope["route"].path.rsplit("/api/", 1)[-1].lstrip("/")
    return (request.method, template) in _SCOPED_ROUTES.get(role, set())


def require_auth(request: Request, auth: AuthServiceDep) -> Principal:
    """Let in only logged-in browsers and programs with an API key.

    A plain function, not a coroutine: FastAPI runs it in a thread, as it
    reads the database.
    """
    if not auth.enabled:
        return ANONYMOUS
    principal = identify(request, auth)
    if principal is None:
        raise LoginRequiredError
    if principal.role and not _permits(principal.role, request):
        raise HTTPException(403, "This key does not grant access to this endpoint")
    return principal


def require_session(principal: Annotated[Principal, Depends(require_auth)]) -> None:
    """Let in only a person logged in with the password.

    An API key must not be able to create other keys: a leaked one could
    otherwise survive its own revocation.
    """
    if principal.kind != "session":
        raise SessionRequiredError


PrincipalDep = Annotated[Principal, Depends(require_auth)]


class StreamGuard:
    """Tells a long-lived stream when to stop serving its client.

    A request is checked once, when it arrives; a stream of events goes on
    for hours. Without this, logging out everywhere or revoking a key would
    leave the streams already open flowing.
    """

    INTERVAL = 60.0

    def __init__(self, request: Request, auth: AuthServiceDep) -> None:
        self._request = request
        self._auth = auth
        self._checked = time.monotonic()

    async def still_allowed(self) -> bool:
        """Whether the client may still be served. Cheap to call often."""
        if not self._auth.enabled:
            return True
        now = time.monotonic()
        if now - self._checked < self.INTERVAL:
            return True
        self._checked = now
        try:
            principal = await asyncio.to_thread(identify, self._request, self._auth)
        except InvalidApiKeyError:
            return False
        return principal is not None


StreamGuardDep = Annotated[StreamGuard, Depends()]


class OriginGuardMiddleware:
    """Refuse the requests websites make from a visitor's browser.

    Browsers say where a request comes from (``Origin``). It is let through
    when it comes from the web interface itself, from a browser extension, or
    from a website the configuration allows. Programs that are not browsers
    (bots, curl) send no ``Origin`` and are not affected.
    """

    def __init__(
        self, app: ASGIApp, *, allowed_origins: list[str], api_prefix: str
    ) -> None:
        self._app = app
        self._allow_all = "*" in allowed_origins
        self._allowed = {origin.rstrip("/").lower() for origin in allowed_origins}
        self._api_prefix = api_prefix

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self._app(scope, receive, send)
            return

        headers = Headers(scope=scope)
        # "*" opens the API to every website, for requests made with an API
        # key. It never lets other sites act with the session of a logged-in
        # browser: requests carrying its cookie are still checked.
        has_session = f"{SESSION_COOKIE}=" in headers.get("cookie", "")
        if self._allow_all and not has_session:
            await self._app(scope, receive, send)
            return

        origin = headers.get("origin")
        if origin is not None:
            allowed = self._is_allowed(origin, headers.get("host", ""), has_session)
        else:
            # Requests a page makes without reading the answer (<img>, <script>)
            # carry no Origin. Browsers still mark them as coming from
            # another site: nothing of the API is meant to be used that way.
            allowed = not (
                headers.get("sec-fetch-site") == "cross-site"
                and headers.get("sec-fetch-mode") != "navigate"
                and scope["path"].startswith(self._api_prefix)
            )

        if allowed:
            await self._app(scope, receive, send)
            return

        body = json.dumps(
            {
                "error": "forbidden_origin",
                "message": (
                    "Requests from this website are not allowed. Add it to "
                    "YUBAL_CORS_ORIGINS to let it use the API with an API key."
                ),
            }
        ).encode("utf-8")
        await send(
            {
                "type": "http.response.start",
                "status": 403,
                "headers": [
                    (b"content-type", b"application/json"),
                    (b"content-length", str(len(body)).encode("ascii")),
                ],
            }
        )
        await send({"type": "http.response.body", "body": body})

    def _is_allowed(self, origin: str, host: str, has_session: bool) -> bool:
        normalized = origin.rstrip("/").lower()
        try:
            parts = urlsplit(normalized)
        except ValueError:
            return False
        if parts.scheme in EXTENSION_SCHEMES:
            return True
        if not has_session and (self._allow_all or normalized in self._allowed):
            return True
        # The web interface itself: same host and port as the request.
        # Behind a reverse proxy this needs the proxy to pass Host along.
        return parts.scheme in ("http", "https") and parts.netloc == host.lower()


# Names that no public DNS server answers for: nobody outside the local
# network can make them point anywhere.
PRIVATE_SUFFIXES = (
    "localhost",
    "local",
    "lan",
    "home",
    "home.arpa",
    "internal",
    "localdomain",
)


def is_private_host(host: str) -> bool:
    """Whether a Host header names this server in a way only a LAN can.

    True for IP addresses, for names without a dot ("yubal", "nas") and for
    names of the local network ("nas.local"). False for anything a stranger
    could register and point at this server.
    """
    name = host.strip().lower()
    if name.startswith("["):  # [::1]:8000
        name = name[1:].partition("]")[0]
    elif name.count(":") == 1:
        name = name.partition(":")[0]
    name = name.rstrip(".")
    if not name:
        return False
    try:
        ipaddress.ip_address(name)
    except ValueError:
        pass
    else:
        return True
    if "." not in name:
        return True
    return any(name.endswith(f".{suffix}") for suffix in PRIVATE_SUFFIXES)


class PrivateHostMiddleware:
    """Answer only to addresses and names of the local network.

    For servers that run without authentication and were not told their
    names (YUBAL_ALLOWED_HOSTS). Comparing Origin with Host does not stop a
    website whose own name was made to point at this server (DNS rebinding):
    for the browser, and for the origin guard, its pages are this server's.
    With authentication that gains nothing, as the site has no session; with
    none, it would be let in. Such a site needs a public name, which is what
    is refused here.
    """

    def __init__(self, app: ASGIApp) -> None:
        self._app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self._app(scope, receive, send)
            return
        host = Headers(scope=scope).get("host", "")
        # No Host at all: HTTP/1.0 programs, never a browser
        if not host or is_private_host(host):
            await self._app(scope, receive, send)
            return
        body = json.dumps(
            {
                "error": "host_not_allowed",
                "message": (
                    "This server runs without authentication and does not "
                    f"know the name '{host}'. Add it to YUBAL_ALLOWED_HOSTS."
                ),
            }
        ).encode()
        await send(
            {
                "type": "http.response.start",
                "status": 400,
                "headers": [
                    (b"content-type", b"application/json"),
                    (b"content-length", str(len(body)).encode()),
                ],
            }
        )
        await send({"type": "http.response.body", "body": body})
