"""Tests for authentication: the service, the endpoints, the origin guard."""

from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from fastapi import APIRouter, Depends, FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.testclient import TestClient
from sqlalchemy.engine import Engine
from sqlmodel import Session, SQLModel, create_engine, select
from yubal_api.api.exceptions import register_exception_handlers
from yubal_api.api.routes import auth as auth_routes
from yubal_api.api.security import (
    EXTENSION_ORIGIN_REGEX,
    SESSION_COOKIE,
    OriginGuardMiddleware,
    PrivateHostMiddleware,
    StreamGuard,
    is_private_host,
    require_auth,
)
from yubal_api.db.auth import ApiKey, AuthSession
from yubal_api.services.auth_service import (
    API_KEY_PREFIX,
    SESSION_IDLE_TIMEOUT,
    SESSION_MAX_AGE,
    AuthService,
    InvalidCredentials,
    LoginThrottle,
    TooManyAttempts,
)
from yubal_api.settings import Settings

PASSWORD = "correct horse battery staple"
STATIC_KEY = "static-key-0123456789abcdef0123456789abcdef"
ORIGIN = "http://testserver"

pytestmark = pytest.mark.enable_socket


class Clock:
    """A clock the tests move by hand."""

    def __init__(self) -> None:
        self.now = datetime(2026, 1, 1, tzinfo=UTC)
        self.seconds = 0.0

    def __call__(self) -> datetime:
        return self.now

    def monotonic(self) -> float:
        return self.seconds

    def advance(self, delta: timedelta) -> None:
        self.now += delta
        self.seconds += delta.total_seconds()


@pytest.fixture
def clock() -> Clock:
    return Clock()


@pytest.fixture
def db(tmp_path: Path) -> Engine:
    engine = create_engine(
        f"sqlite:///{tmp_path / 'auth.db'}",
        connect_args={"check_same_thread": False},
    )
    SQLModel.metadata.create_all(engine)
    return engine


def make_service(
    db: Engine,
    clock: Clock,
    *,
    enabled: bool = True,
    password: str | None = PASSWORD,
    static_keys: list[str] | None = None,
) -> AuthService:
    return AuthService(
        db,
        enabled=enabled,
        password=password,
        static_keys=static_keys,
        throttle=LoginThrottle(clock=clock.monotonic),
        clock=clock,
    )


@pytest.fixture
def service(db: Engine, clock: Clock) -> AuthService:
    return make_service(db, clock, static_keys=[STATIC_KEY])


def make_client(
    service: AuthService, *, cors_origins: list[str] | None = None
) -> TestClient:
    """An app wired like the real one: public, protected, and the guards."""
    origins = cors_origins or []
    app = FastAPI()
    app.state.auth = service
    register_exception_handlers(app)

    api = APIRouter(prefix="/api")
    api.include_router(auth_routes.public_router)
    protected = APIRouter(dependencies=[Depends(require_auth)])
    protected.include_router(auth_routes.router)
    protected.include_router(auth_routes.keys_router)

    @protected.get("/jobs")
    def list_jobs() -> dict[str, list[str]]:
        return {"jobs": []}

    @protected.post("/jobs")
    def create_job() -> dict[str, str]:
        return {"id": "1"}

    @protected.delete("/jobs/{job_id}")
    def delete_job(job_id: str) -> str:
        return job_id

    @protected.post("/jobs/{job_id}/retry")
    def retry_job(job_id: str) -> str:
        return job_id

    api.include_router(protected)
    app.include_router(api)

    allow_all = "*" in origins
    app.add_middleware(
        CORSMiddleware,  # type: ignore[arg-type]
        allow_origins=["*"] if allow_all else origins,
        allow_origin_regex=None if allow_all else EXTENSION_ORIGIN_REGEX,
        allow_credentials=False,
        allow_methods=["*"],
        allow_headers=["*"],
    )
    app.add_middleware(
        OriginGuardMiddleware,  # type: ignore[arg-type]
        allowed_origins=origins,
        api_prefix="/api",
    )
    return TestClient(app)


@pytest.fixture
def client(service: AuthService) -> Iterator[TestClient]:
    with make_client(service) as test_client:
        yield test_client


def log_in(client: TestClient) -> None:
    response = client.post(
        "/api/auth/login", json={"password": PASSWORD}, headers={"Origin": ORIGIN}
    )
    assert response.status_code == 204, response.text


# =============================================================================
# The service
# =============================================================================


class TestPasswordLogin:
    def test_right_password_opens_a_session(self, service: AuthService) -> None:
        token = service.login(PASSWORD, "1.2.3.4")

        principal = service.authenticate_session(token)
        assert principal is not None
        assert principal.kind == "session"

    @pytest.mark.parametrize("password", ["", "wrong", PASSWORD + " ", PASSWORD[:-1]])
    def test_wrong_password_is_refused(
        self, service: AuthService, password: str
    ) -> None:
        with pytest.raises(InvalidCredentials):
            service.login(password, "1.2.3.4")

    def test_no_password_configured_lets_nobody_in(
        self, db: Engine, clock: Clock
    ) -> None:
        service = make_service(db, clock, password=None)

        assert not service.password_configured
        for attempt in ("", "password", "None"):
            with pytest.raises(InvalidCredentials):
                service.login(attempt, "1.2.3.4")

    def test_token_is_not_stored(self, service: AuthService, db: Engine) -> None:
        token = service.login(PASSWORD, "1.2.3.4")

        with Session(db) as session:
            rows = session.exec(select(AuthSession)).all()
        assert len(rows) == 1
        assert token not in rows[0].token_hash
        assert len(rows[0].token_hash) == 64

    def test_unknown_tokens_are_refused(self, service: AuthService) -> None:
        service.login(PASSWORD, "1.2.3.4")

        assert service.authenticate_session("") is None
        assert service.authenticate_session("not-a-token") is None

    def test_logout_closes_the_session(self, service: AuthService) -> None:
        token = service.login(PASSWORD, "1.2.3.4")
        other = service.login(PASSWORD, "1.2.3.4")

        service.logout(token)

        assert service.authenticate_session(token) is None
        assert service.authenticate_session(other) is not None

    def test_logout_everywhere(self, service: AuthService) -> None:
        tokens = [service.login(PASSWORD, "1.2.3.4") for _ in range(3)]

        assert service.logout_everywhere() == 3
        assert all(service.authenticate_session(t) is None for t in tokens)


class TestSessionExpiry:
    def test_session_in_use_stays_open(
        self, service: AuthService, clock: Clock
    ) -> None:
        token = service.login(PASSWORD, "1.2.3.4")

        for _ in range(4):
            clock.advance(SESSION_IDLE_TIMEOUT - timedelta(days=10))
            assert service.authenticate_session(token) is not None

    def test_idle_session_expires(self, service: AuthService, clock: Clock) -> None:
        token = service.login(PASSWORD, "1.2.3.4")

        clock.advance(SESSION_IDLE_TIMEOUT + timedelta(seconds=1))

        assert service.authenticate_session(token) is None

    def test_session_ends_after_the_maximum_age(
        self, service: AuthService, clock: Clock
    ) -> None:
        token = service.login(PASSWORD, "1.2.3.4")

        elapsed = timedelta(0)
        while elapsed <= SESSION_MAX_AGE:
            clock.advance(timedelta(days=7))
            elapsed += timedelta(days=7)
            alive = service.authenticate_session(token) is not None
            assert alive == (elapsed <= SESSION_MAX_AGE)

    def test_expired_sessions_are_deleted_at_the_next_login(
        self, service: AuthService, clock: Clock, db: Engine
    ) -> None:
        service.login(PASSWORD, "1.2.3.4")
        clock.advance(SESSION_IDLE_TIMEOUT + timedelta(days=1))

        service.login(PASSWORD, "1.2.3.4")

        with Session(db) as session:
            assert len(session.exec(select(AuthSession)).all()) == 1


class TestLoginThrottle:
    def test_repeated_failures_lock_the_client_out(
        self, service: AuthService, clock: Clock
    ) -> None:
        for _ in range(LoginThrottle.FREE_ATTEMPTS):
            with pytest.raises(InvalidCredentials):
                service.login("wrong", "1.2.3.4")

        # Even the right password has to wait
        with pytest.raises(TooManyAttempts) as locked:
            service.login(PASSWORD, "1.2.3.4")
        assert 0 < locked.value.retry_after <= LoginThrottle.BASE_DELAY + 1

        # Other clients are not affected
        service.login(PASSWORD, "5.6.7.8")

        clock.advance(timedelta(seconds=LoginThrottle.BASE_DELAY + 1))
        service.login(PASSWORD, "1.2.3.4")

    def test_the_pause_grows_and_is_capped(self, clock: Clock) -> None:
        throttle = LoginThrottle(clock=clock.monotonic)
        delays = []
        for _ in range(LoginThrottle.FREE_ATTEMPTS + 8):
            try:
                throttle.check("c")
            except TooManyAttempts as e:
                delays.append(e.retry_after)
                clock.advance(timedelta(seconds=e.retry_after))
            throttle.failure("c")

        assert delays == sorted(delays)
        assert delays[1] > delays[0]
        assert max(delays) <= LoginThrottle.MAX_DELAY + 1

    def test_success_forgets_earlier_failures(self, clock: Clock) -> None:
        throttle = LoginThrottle(clock=clock.monotonic)
        for _ in range(LoginThrottle.FREE_ATTEMPTS - 1):
            throttle.failure("c")
        throttle.success("c")

        for _ in range(LoginThrottle.FREE_ATTEMPTS - 1):
            throttle.failure("c")
        throttle.check("c")

    def test_failures_from_many_addresses_are_limited_together(
        self, clock: Clock
    ) -> None:
        throttle = LoginThrottle(clock=clock.monotonic)
        for n in range(LoginThrottle.GLOBAL_LIMIT):
            throttle.check(f"client-{n}")
            throttle.failure(f"client-{n}")

        with pytest.raises(TooManyAttempts):
            throttle.check("someone-new")

        clock.advance(timedelta(seconds=LoginThrottle.GLOBAL_WINDOW + 1))
        throttle.check("someone-new")

    def test_memory_is_bounded(self, clock: Clock) -> None:
        throttle = LoginThrottle(clock=clock.monotonic)
        throttle.MAX_CLIENTS = 100
        for n in range(1000):
            throttle.failure(f"client-{n}")

        assert len(throttle._clients) <= 100


class TestApiKeys:
    def test_created_key_works_until_revoked(self, service: AuthService) -> None:
        row, key = service.create_key("telegram bot")

        assert key.startswith(API_KEY_PREFIX)
        assert len(key) > 40
        principal = service.authenticate_key(key)
        assert principal is not None
        assert (principal.kind, principal.name) == ("api_key", "telegram bot")

        assert service.revoke_key(row.id) is True
        assert service.authenticate_key(key) is None
        assert service.revoke_key(row.id) is False

    def test_keys_are_unique_and_not_stored(
        self, service: AuthService, db: Engine
    ) -> None:
        keys = {service.create_key("k")[1] for _ in range(20)}
        assert len(keys) == 20

        with Session(db) as session:
            rows = session.exec(select(ApiKey)).all()
        stored = " ".join(f"{r.key_hash} {r.prefix} {r.name}" for r in rows)
        assert not any(key in stored for key in keys)
        # What is shown of a key does not help guessing it
        assert all(len(r.prefix) <= len(API_KEY_PREFIX) + 4 for r in rows)

    def test_key_from_the_configuration(self, service: AuthService) -> None:
        principal = service.authenticate_key(STATIC_KEY)

        assert principal is not None
        assert principal.kind == "api_key"
        assert service.static_key_count == 1
        assert service.list_keys() == []

    @pytest.mark.parametrize(
        "key", ["", "yubal_", "yubal_wrong", STATIC_KEY[:-1], STATIC_KEY + "x"]
    )
    def test_other_keys_are_refused(self, service: AuthService, key: str) -> None:
        service.create_key("k")

        assert service.authenticate_key(key) is None

    def test_last_use_is_recorded(self, service: AuthService, clock: Clock) -> None:
        _, key = service.create_key("k")
        assert service.list_keys()[0].last_used_at is None

        clock.advance(timedelta(hours=1))
        service.authenticate_key(key)

        last_used = service.list_keys()[0].last_used_at
        assert last_used is not None
        assert last_used.replace(tzinfo=UTC) == clock.now

    def test_a_session_token_is_not_an_api_key(self, service: AuthService) -> None:
        token = service.login(PASSWORD, "1.2.3.4")
        _, key = service.create_key("k")

        assert service.authenticate_key(token) is None
        assert service.authenticate_session(key) is None


# =============================================================================
# The endpoints
# =============================================================================


class TestProtectedRoutes:
    def test_nothing_without_credentials(self, client: TestClient) -> None:
        response = client.get("/api/jobs")

        assert response.status_code == 401
        assert response.json()["error"] == "login_required"
        assert response.headers["www-authenticate"] == "Bearer"

    def test_api_key_as_bearer_token(
        self, client: TestClient, service: AuthService
    ) -> None:
        _, key = service.create_key("k")

        response = client.get("/api/jobs", headers={"Authorization": f"Bearer {key}"})

        assert response.status_code == 200

    def test_api_key_in_its_own_header(self, client: TestClient) -> None:
        # Authorization may be taken by the basic auth of a reverse proxy
        response = client.get(
            "/api/jobs",
            headers={"Authorization": "Basic dXNlcjpwYXNz", "X-API-Key": STATIC_KEY},
        )

        assert response.status_code == 200

    @pytest.mark.parametrize(
        "headers",
        [
            {"Authorization": "Bearer wrong"},
            {"Authorization": "Bearer"},
            {"Authorization": f"Basic {STATIC_KEY}"},
            {"Authorization": STATIC_KEY},
            {"X-API-Key": "wrong"},
        ],
    )
    def test_wrong_credentials(
        self, client: TestClient, headers: dict[str, str]
    ) -> None:
        response = client.get("/api/jobs", headers=headers)

        assert response.status_code == 401
        assert response.json()["error"] in ("invalid_api_key", "login_required")

    def test_wrong_key_is_not_covered_by_a_session(self, client: TestClient) -> None:
        log_in(client)

        response = client.get("/api/jobs", headers={"X-API-Key": "wrong"})

        assert response.status_code == 401
        assert response.json()["error"] == "invalid_api_key"

    def test_key_in_the_url_is_not_accepted(self, client: TestClient) -> None:
        # URLs end up in logs and histories
        response = client.get(f"/api/jobs?api_key={STATIC_KEY}&key={STATIC_KEY}")

        assert response.status_code == 401


class TestLoginEndpoint:
    def test_login_sets_a_guarded_cookie(self, client: TestClient) -> None:
        response = client.post("/api/auth/login", json={"password": PASSWORD})

        assert response.status_code == 204
        cookie = response.headers["set-cookie"].lower()
        assert cookie.startswith(f"{SESSION_COOKIE}=")
        assert "httponly" in cookie
        assert "samesite=strict" in cookie
        assert "path=/" in cookie
        # Plain http here: a Secure cookie would never come back
        assert "secure" not in cookie
        assert client.get("/api/jobs").status_code == 200

    def test_cookie_is_secure_over_https(self, service: AuthService) -> None:
        with TestClient(
            make_client(service).app, base_url="https://testserver"
        ) as https:
            response = https.post("/api/auth/login", json={"password": PASSWORD})

        assert "secure" in response.headers["set-cookie"].lower()

    def test_wrong_password(self, client: TestClient) -> None:
        response = client.post("/api/auth/login", json={"password": "wrong"})

        assert response.status_code == 401
        assert response.json()["error"] == "invalid_credentials"
        assert "set-cookie" not in response.headers

    def test_too_many_attempts(self, client: TestClient) -> None:
        for _ in range(LoginThrottle.FREE_ATTEMPTS):
            client.post("/api/auth/login", json={"password": "wrong"})

        response = client.post("/api/auth/login", json={"password": PASSWORD})

        assert response.status_code == 429
        body = response.json()
        assert body["error"] == "too_many_attempts"
        assert body["retry_after"] > 0
        assert int(response.headers["retry-after"]) == body["retry_after"]

    def test_logout(self, client: TestClient) -> None:
        log_in(client)
        token = client.cookies.get(SESSION_COOKIE)
        assert token

        assert client.post("/api/auth/logout").status_code == 204

        assert client.get("/api/jobs").status_code == 401
        # The token is dead on the server too, not just forgotten by the browser
        client.cookies.set(SESSION_COOKIE, token)
        assert client.get("/api/jobs").status_code == 401

    def test_logout_without_a_session_is_fine(self, client: TestClient) -> None:
        assert client.post("/api/auth/logout").status_code == 204


class TestSecEndpoint:
    """How clients tell yubal-sec from yubal."""

    def app(self, service: AuthService) -> FastAPI:
        from yubal_api.api.routes import health

        app = make_client(service).app
        assert isinstance(app, FastAPI)
        app.include_router(health.router, prefix="/api")
        return app

    def test_needs_no_login(self, service: AuthService) -> None:
        with TestClient(self.app(service)) as client:
            response = client.get("/api/sec")

        assert response.status_code == 200
        body = response.json()
        assert body["ok"] is True
        assert body["name"] == "yubal-sec"
        assert body["version"]

    def test_same_answer_without_authentication(self, db: Engine, clock: Clock) -> None:
        service = make_service(db, clock, enabled=False, password=None)
        with TestClient(self.app(service)) as client:
            assert client.get("/api/sec").json()["ok"] is True


class TestStatusEndpoint:
    def test_tells_what_is_needed(self, client: TestClient) -> None:
        assert client.get("/api/auth/status").json() == {
            "auth_enabled": True,
            "password_configured": True,
            "authenticated": False,
            "method": None,
        }

    def test_with_a_session(self, client: TestClient) -> None:
        log_in(client)

        status = client.get("/api/auth/status").json()

        assert (status["authenticated"], status["method"]) == (True, "session")

    def test_with_an_api_key(self, client: TestClient) -> None:
        status = client.get(
            "/api/auth/status", headers={"X-API-Key": STATIC_KEY}
        ).json()

        assert (status["authenticated"], status["method"]) == (True, "api_key")

    def test_with_a_wrong_api_key(self, client: TestClient) -> None:
        response = client.get("/api/auth/status", headers={"X-API-Key": "wrong"})

        assert response.status_code == 200
        assert response.json()["authenticated"] is False

    def test_nothing_configured(self, db: Engine, clock: Clock) -> None:
        with make_client(make_service(db, clock, password=None)) as client:
            status = client.get("/api/auth/status").json()
            login = client.post("/api/auth/login", json={"password": "anything"})
            jobs = client.get("/api/jobs")

        assert status["auth_enabled"] is True
        assert status["password_configured"] is False
        assert status["authenticated"] is False
        # Closed, not open, when nobody set it up
        assert login.status_code == 401
        assert jobs.status_code == 401


class TestKeyManagement:
    def test_create_list_revoke(self, client: TestClient) -> None:
        log_in(client)

        created = client.post("/api/auth/keys", json={"name": "extension"})
        assert created.status_code == 201
        key = created.json()["key"]
        assert key.startswith(API_KEY_PREFIX)

        listing = client.get("/api/auth/keys").json()
        assert [k["name"] for k in listing["items"]] == ["extension"]
        assert listing["configured_keys"] == 1
        assert key not in str(listing)
        assert key.startswith(listing["items"][0]["prefix"])

        fresh = TestClient(client.app)
        assert fresh.get("/api/jobs", headers={"X-API-Key": key}).status_code == 200

        key_id = created.json()["id"]
        assert client.delete(f"/api/auth/keys/{key_id}").status_code == 204
        assert fresh.get("/api/jobs", headers={"X-API-Key": key}).status_code == 401
        assert client.delete(f"/api/auth/keys/{key_id}").status_code == 404

    def test_an_api_key_cannot_manage_keys(self, client: TestClient) -> None:
        headers = {"X-API-Key": STATIC_KEY}

        for response in (
            client.get("/api/auth/keys", headers=headers),
            client.post("/api/auth/keys", json={"name": "x"}, headers=headers),
            client.post("/api/auth/logout-everywhere", headers=headers),
        ):
            assert response.status_code == 403
            assert response.json()["error"] == "session_required"

    def test_keys_need_a_login(self, client: TestClient) -> None:
        assert client.get("/api/auth/keys").status_code == 401
        assert client.post("/api/auth/keys", json={"name": "x"}).status_code == 401

    @pytest.mark.parametrize("name", ["", "x" * 101])
    def test_name_is_validated(self, client: TestClient, name: str) -> None:
        log_in(client)

        assert client.post("/api/auth/keys", json={"name": name}).status_code == 422

    def test_logout_everywhere(self, client: TestClient) -> None:
        log_in(client)
        other = TestClient(client.app)
        log_in(other)

        assert client.post("/api/auth/logout-everywhere").status_code == 204

        assert other.get("/api/jobs").status_code == 401


class TestAuthenticationOff:
    """YUBAL_AUTH=off: as before, for the clients that cannot send a key."""

    @pytest.fixture
    def open_client(self, db: Engine, clock: Clock) -> Iterator[TestClient]:
        service = make_service(db, clock, enabled=False, password=None)
        with make_client(service) as test_client:
            yield test_client

    def test_no_credentials_needed(self, open_client: TestClient) -> None:
        assert open_client.get("/api/jobs").status_code == 200
        assert open_client.post("/api/jobs").status_code == 200

    def test_clients_sending_a_key_anyway_still_work(
        self, open_client: TestClient
    ) -> None:
        response = open_client.get("/api/jobs", headers={"X-API-Key": "whatever"})

        assert response.status_code == 200

    def test_status_says_so(self, open_client: TestClient) -> None:
        assert open_client.get("/api/auth/status").json() == {
            "auth_enabled": False,
            "password_configured": False,
            "authenticated": True,
            "method": None,
        }

    def test_there_is_nothing_to_log_in_to(self, open_client: TestClient) -> None:
        response = open_client.post("/api/auth/login", json={"password": "x"})

        assert response.status_code == 409
        assert response.json()["error"] == "auth_disabled"

    def test_keys_cannot_be_managed(self, open_client: TestClient) -> None:
        assert open_client.get("/api/auth/keys").status_code == 403

    def test_websites_are_still_kept_out(self, open_client: TestClient) -> None:
        response = open_client.post(
            "/api/jobs", headers={"Origin": "https://evil.example"}
        )

        assert response.status_code == 403
        assert response.json()["error"] == "forbidden_origin"

    def test_browser_extensions_still_work(self, open_client: TestClient) -> None:
        origin = "chrome-extension://abcdefghijklmnopabcdefghijklmnop"

        preflight = open_client.options(
            "/api/jobs",
            headers={
                "Origin": origin,
                "Access-Control-Request-Method": "POST",
                "Access-Control-Request-Headers": "content-type",
            },
        )
        response = open_client.post("/api/jobs", headers={"Origin": origin})

        assert preflight.status_code == 200
        assert preflight.headers["access-control-allow-origin"] == origin
        assert response.status_code == 200
        assert response.headers["access-control-allow-origin"] == origin


@pytest.mark.asyncio
class TestStreamGuard:
    """Streams of events are cut when their session or key stops being good."""

    def guard(
        self, service: AuthService, monkeypatch: pytest.MonkeyPatch, **headers: str
    ) -> StreamGuard:
        from starlette.requests import Request

        raw = [(k.lower().encode(), v.encode()) for k, v in headers.items()]
        request = Request({"type": "http", "headers": raw})
        # Every call is a new check
        monkeypatch.setattr(StreamGuard, "INTERVAL", 0.0)
        return StreamGuard(request, service)

    async def test_session_closed_elsewhere(
        self, service: AuthService, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        token = service.login(PASSWORD, "1.2.3.4")
        guard = self.guard(service, monkeypatch, Cookie=f"{SESSION_COOKIE}={token}")
        assert await guard.still_allowed()

        service.logout_everywhere()

        assert not await guard.still_allowed()

    async def test_revoked_key(
        self, service: AuthService, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        row, key = service.create_key("k")
        guard = self.guard(service, monkeypatch, Authorization=f"Bearer {key}")
        assert await guard.still_allowed()

        service.revoke_key(row.id)

        assert not await guard.still_allowed()

    async def test_checks_are_spaced_out(self, service: AuthService) -> None:
        from starlette.requests import Request

        # No credentials at all: only a check would notice
        guard = StreamGuard(Request({"type": "http", "headers": []}), service)

        assert await guard.still_allowed()

    async def test_nothing_to_check_without_authentication(
        self, db: Engine, clock: Clock, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        guard = self.guard(make_service(db, clock, enabled=False), monkeypatch)

        assert await guard.still_allowed()


# =============================================================================
# The origin guard
# =============================================================================


class TestOriginGuard:
    @pytest.mark.parametrize(
        "origin",
        [
            "http://testserver",
            "https://testserver",
            "HTTP://TestServer",
            "chrome-extension://abcdefghijklmnopabcdefghijklmnop",
            "moz-extension://0f8fad5b-d9cb-469f-a165-70867728950e",
            "safari-web-extension://0F8FAD5B-D9CB-469F-A165-70867728950E",
        ],
    )
    def test_allowed_origins(self, client: TestClient, origin: str) -> None:
        response = client.post(
            "/api/jobs", headers={"Origin": origin, "X-API-Key": STATIC_KEY}
        )

        assert response.status_code == 200

    @pytest.mark.parametrize(
        "origin",
        [
            "https://evil.example",
            "http://testserver.evil.example",
            "http://testserver:8080",
            "http://evil.example/http://testserver",
            "http://testserver@evil.example",
            "null",
            "",
            "file://",
            "javascript:alert(1)",
        ],
    )
    def test_other_websites_are_refused(self, client: TestClient, origin: str) -> None:
        for method in ("GET", "POST", "DELETE", "OPTIONS"):
            response = client.request(
                method,
                "/api/jobs",
                headers={"Origin": origin, "X-API-Key": STATIC_KEY},
            )

            assert response.status_code == 403, (method, origin)
            assert response.json()["error"] == "forbidden_origin"

    def test_login_cannot_be_forced_from_another_site(self, client: TestClient) -> None:
        response = client.post(
            "/api/auth/login",
            json={"password": PASSWORD},
            headers={"Origin": "https://evil.example"},
        )

        assert response.status_code == 403
        assert "set-cookie" not in response.headers

    def test_requests_that_hide_their_origin(self, client: TestClient) -> None:
        # <img src="http://yubal/api/..."> on another site
        embedded = client.get(
            "/api/jobs",
            headers={
                "Sec-Fetch-Site": "cross-site",
                "Sec-Fetch-Mode": "no-cors",
                "X-API-Key": STATIC_KEY,
            },
        )
        # A link to the server, clicked on another site
        link = client.get(
            "/api/jobs",
            headers={
                "Sec-Fetch-Site": "cross-site",
                "Sec-Fetch-Mode": "navigate",
                "X-API-Key": STATIC_KEY,
            },
        )

        assert embedded.status_code == 403
        assert link.status_code == 200

    def test_programs_send_no_origin(self, client: TestClient) -> None:
        assert client.get("/api/jobs", headers={"X-API-Key": STATIC_KEY}).is_success

    def test_configured_website_may_use_an_api_key(self, service: AuthService) -> None:
        origin = "https://dashboard.example"
        origins = Settings.model_validate(
            {"root": ".", "cors_origins": [f" {origin}/ "]}
        ).cors_origins
        with make_client(service, cors_origins=origins) as client:
            allowed = client.get(
                "/api/jobs", headers={"Origin": origin, "X-API-Key": STATIC_KEY}
            )
            other = client.get(
                "/api/jobs",
                headers={"Origin": "https://evil.example", "X-API-Key": STATIC_KEY},
            )

        assert allowed.status_code == 200
        assert allowed.headers["access-control-allow-origin"] == origin
        assert other.status_code == 403

    @pytest.mark.parametrize("origins", [["*"], ["https://evil.example"]])
    def test_no_website_may_ride_a_session(
        self, service: AuthService, origins: list[str]
    ) -> None:
        with make_client(service, cors_origins=origins) as client:
            log_in(client)
            with_key = TestClient(client.app).get(
                "/api/jobs",
                headers={"Origin": "https://evil.example", "X-API-Key": STATIC_KEY},
            )
            with_cookie = client.post(
                "/api/jobs", headers={"Origin": "https://evil.example"}
            )
            own_page = client.post("/api/jobs", headers={"Origin": ORIGIN})

        # Allowed for what an API key can do, never for the cookie
        assert with_key.status_code == 200
        assert with_cookie.status_code == 403
        assert own_page.status_code == 200

    def test_cors_never_allows_credentials(self, service: AuthService) -> None:
        with make_client(service, cors_origins=["*"]) as client:
            response = client.options(
                "/api/jobs",
                headers={
                    "Origin": "https://anything.example",
                    "Access-Control-Request-Method": "POST",
                    "Access-Control-Request-Headers": "authorization",
                },
            )

        assert response.headers["access-control-allow-origin"] == "*"
        assert "access-control-allow-credentials" not in response.headers


class TestPrivateHosts:
    """Without authentication, only names of the local network are served."""

    @pytest.mark.parametrize(
        "host",
        [
            "localhost",
            "localhost:8000",
            "127.0.0.1:8000",
            "192.168.1.20",
            "10.0.0.5:8000",
            "[::1]:8000",
            "[fd00::1]",
            "yubal:8000",
            "NAS",
            "nas.local",
            "music.home.arpa:8000",
            "yubal.lan.",
            "app.localhost",
        ],
    )
    def test_local_names(self, host: str) -> None:
        assert is_private_host(host)

    @pytest.mark.parametrize(
        "host",
        [
            "evil.example",
            "evil.example:8000",
            "192.168.1.20.evil.example",
            "localhost.evil.example",
            "notlocal",
            "evil.local.example.com",
            "",
            ":8000",
        ],
    )
    def test_names_anyone_could_own(self, host: str) -> None:
        assert is_private_host(host) == (host == "notlocal")

    def test_rebinding_website_is_refused(self, db: Engine, clock: Clock) -> None:
        service = make_service(db, clock, enabled=False, password=None)
        app = make_client(service).app
        app.add_middleware(PrivateHostMiddleware)  # type: ignore[arg-type]

        # A page of evil.example, whose name now points at this server: for
        # the browser it is the same origin
        with TestClient(app, base_url="http://evil.example:8000") as attacker:
            response = attacker.post(
                "/api/jobs", headers={"Origin": "http://evil.example:8000"}
            )
        with TestClient(app, base_url="http://192.168.1.20:8000") as owner:
            allowed = owner.post(
                "/api/jobs", headers={"Origin": "http://192.168.1.20:8000"}
            )

        assert response.status_code == 400
        assert response.json()["error"] == "host_not_allowed"
        assert "YUBAL_ALLOWED_HOSTS" in response.json()["message"]
        assert allowed.status_code == 200


# =============================================================================
# Settings
# =============================================================================


class TestAuthSettings:
    def settings(self, tmp_path: Path, **values: object) -> Settings:
        return Settings.model_validate({"root": tmp_path, **values})

    def test_closed_by_default(self, tmp_path: Path) -> None:
        settings = self.settings(tmp_path)

        assert settings.auth is True
        assert settings.load_auth_password() is None
        assert settings.load_api_keys() == []
        # No website may call the API unless told so
        assert settings.cors_origins == []

    def test_password_from_a_file(self, tmp_path: Path) -> None:
        secret = tmp_path / "password"
        secret.write_text(" pass word \n", encoding="utf-8")

        settings = self.settings(tmp_path, auth_password_file=secret)

        assert settings.load_auth_password() == " pass word "

    def test_password_is_not_printed(self, tmp_path: Path) -> None:
        settings = self.settings(tmp_path, auth_password=PASSWORD, api_key=STATIC_KEY)

        assert PASSWORD not in repr(settings)
        assert STATIC_KEY not in repr(settings)
        assert settings.load_auth_password() == PASSWORD

    def test_empty_password_is_no_password(self, tmp_path: Path) -> None:
        assert self.settings(tmp_path, auth_password="").load_auth_password() is None

    def test_keys_from_a_file(self, tmp_path: Path) -> None:
        secret = tmp_path / "keys"
        secret.write_text(f"# the bot\n{STATIC_KEY}\n\n  {STATIC_KEY}2  \n", "utf-8")

        settings = self.settings(tmp_path, api_key_file=secret, api_key=STATIC_KEY)

        assert settings.load_api_keys() == [STATIC_KEY, STATIC_KEY, STATIC_KEY + "2"]

    @pytest.mark.parametrize(
        "values",
        [
            {"api_key": "short"},
            {"api_key": "a key with spaces that is long enough anyway"},
            {"auth_password_file": Path("/nonexistent/password")},
            {"api_key_file": Path("/nonexistent/keys")},
        ],
    )
    def test_unusable_secrets_fail_at_startup(
        self, tmp_path: Path, values: dict[str, object]
    ) -> None:
        with pytest.raises(ValueError):
            self.settings(tmp_path, **values)

    def test_password_given_twice(self, tmp_path: Path) -> None:
        secret = tmp_path / "password"
        secret.write_text("one", encoding="utf-8")

        with pytest.raises(ValueError, match="not both"):
            self.settings(tmp_path, auth_password="two", auth_password_file=secret)

    def test_empty_password_file(self, tmp_path: Path) -> None:
        secret = tmp_path / "password"
        secret.write_text("\n", encoding="utf-8")

        with pytest.raises(ValueError, match="empty"):
            self.settings(tmp_path, auth_password_file=secret)

    @pytest.mark.parametrize("value", ["off", "false", "0"])
    def test_can_be_turned_off(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, value: str
    ) -> None:
        monkeypatch.setenv("YUBAL_ROOT", str(tmp_path))
        monkeypatch.setenv("YUBAL_AUTH", value)

        assert Settings().auth is False


def test_file_keys_are_limited_to_their_roles(db: Engine) -> None:
    service = AuthService(
        db, scoped_keys={"bot-secret": "bot", "worker-secret": "import"}
    )
    with make_client(service) as client:
        client.headers.update({"X-API-Key": "worker-secret"})
        assert client.get("/api/jobs").status_code == 200
        assert client.post("/api/jobs").status_code == 403
        client.headers.update({"X-API-Key": "bot-secret"})
        assert client.post("/api/jobs").status_code == 200
        assert client.post("/api/jobs/123/retry").status_code == 200
        assert client.delete("/api/jobs/123").status_code == 403
        assert client.get("/api/auth/keys").status_code == 403
