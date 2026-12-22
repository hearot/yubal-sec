"""Who may use the API: the password, the sessions it opens, and the API keys.

There is one user. People log in with the password and get a session cookie;
programs send an API key. Keys are either created at run time (stored hashed
in the database, revocable one by one) or given in the configuration, for
deployments that are declared rather than clicked together.
"""

import hashlib
import hmac
import logging
import os
import secrets
import threading
import time
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Literal
from uuid import UUID

from sqlalchemy import Engine
from sqlmodel import Session, col, delete, select

from yubal_api.db.auth import ApiKey, AuthSession

logger = logging.getLogger(__name__)

API_KEY_PREFIX = "yubal_"
# Shown in the interface to tell keys apart: the prefix and four characters
API_KEY_VISIBLE_CHARS = len(API_KEY_PREFIX) + 4
# A session ends after this long without a request...
SESSION_IDLE_TIMEOUT = timedelta(days=30)
# ...and in any case this long after the login
SESSION_MAX_AGE = timedelta(days=90)
# Writing "last seen" at every request would be a write per request
TOUCH_INTERVAL = timedelta(minutes=1)

# scrypt parameters (interactive logins, about 16 MiB and 50 ms)
_SCRYPT_N = 2**14
_SCRYPT_R = 8
_SCRYPT_P = 1


@dataclass(frozen=True)
class Principal:
    """Who is behind a request."""

    kind: Literal["anonymous", "session", "api_key"]
    name: str = ""
    role: str | None = None


ANONYMOUS = Principal(kind="anonymous")


class InvalidCredentials(Exception):
    """The password is wrong."""


class TooManyAttempts(Exception):
    """Too many wrong passwords: wait before trying again."""

    def __init__(self, retry_after: float) -> None:
        self.retry_after = max(1, int(retry_after) + 1)
        super().__init__(f"Too many attempts, retry in {self.retry_after} seconds")


def _sha256(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def _aware(moment: datetime) -> datetime:
    """SQLite gives back naive datetimes: they were stored as UTC."""
    return moment if moment.tzinfo else moment.replace(tzinfo=UTC)


class LoginThrottle:
    """Slows down password guessing.

    Each client gets a few free attempts, then a pause that doubles with
    every further failure. Since addresses are cheap to change, the failures
    of all clients together are limited too.
    """

    FREE_ATTEMPTS = 5
    BASE_DELAY = 30.0
    MAX_DELAY = 900.0
    GLOBAL_LIMIT = 30
    GLOBAL_WINDOW = 300.0
    # Clients that failed and never came back are forgotten after this long
    FORGET_AFTER = 3600.0
    MAX_CLIENTS = 10_000

    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        self._clock = clock
        self._lock = threading.Lock()
        # client -> (consecutive failures, time of the last one, locked until)
        self._clients: dict[str, tuple[int, float, float]] = {}
        self._failures: deque[float] = deque()

    def check(self, client: str) -> None:
        """Raise TooManyAttempts if the client has to wait."""
        now = self._clock()
        with self._lock:
            _, _, locked_until = self._clients.get(client, (0, 0.0, 0.0))
            if locked_until > now:
                raise TooManyAttempts(locked_until - now)
            while self._failures and self._failures[0] <= now - self.GLOBAL_WINDOW:
                self._failures.popleft()
            if len(self._failures) >= self.GLOBAL_LIMIT:
                raise TooManyAttempts(self._failures[0] + self.GLOBAL_WINDOW - now)

    def failure(self, client: str) -> None:
        now = self._clock()
        with self._lock:
            self._failures.append(now)
            if len(self._clients) >= self.MAX_CLIENTS:
                self._forget_old(now)
            count = self._clients.get(client, (0, 0.0, 0.0))[0] + 1
            locked_until = 0.0
            if count >= self.FREE_ATTEMPTS:
                delay = self.BASE_DELAY * 2 ** (count - self.FREE_ATTEMPTS)
                locked_until = now + min(delay, self.MAX_DELAY)
            self._clients[client] = (count, now, locked_until)

    def success(self, client: str) -> None:
        with self._lock:
            self._clients.pop(client, None)

    def _forget_old(self, now: float) -> None:
        cutoff = now - self.FORGET_AFTER
        self._clients = {
            client: state
            for client, state in self._clients.items()
            if state[1] > cutoff or state[2] > now
        }
        if len(self._clients) >= self.MAX_CLIENTS:
            # Under attack from many addresses the global limit does the work
            self._clients.clear()


class AuthService:
    """Checks passwords, sessions and API keys."""

    def __init__(
        self,
        engine: Engine,
        *,
        enabled: bool = True,
        password: str | None = None,
        static_keys: list[str] | None = None,
        scoped_keys: dict[str, str] | None = None,
        throttle: LoginThrottle | None = None,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self._engine = engine
        self._enabled = enabled
        self._clock = clock
        self._throttle = throttle or LoginThrottle()

        # The password is kept as a salted hash only, even in memory
        self._salt = os.urandom(16)
        self._password_hash = self._hash_password(password) if password else None
        # The hash compared against when no password is set, so that the
        # answer takes the same time
        self._dummy_hash = self._hash_password(secrets.token_urlsafe(16))

        self._static_key_hashes: dict[str, str | None] = {
            _sha256(key): None for key in static_keys or []
        }
        self._static_key_hashes.update(
            {_sha256(key): role for key, role in (scoped_keys or {}).items()}
        )

    # -- State ----------------------------------------------------------------

    @property
    def enabled(self) -> bool:
        """Whether requests have to prove who they come from."""
        return self._enabled

    @property
    def password_configured(self) -> bool:
        """Whether there is a password to log in with."""
        return self._password_hash is not None

    @property
    def configured(self) -> bool:
        """Whether there is any way in at all."""
        return self.password_configured or bool(self._static_key_hashes)

    # -- Password and sessions ------------------------------------------------

    def _hash_password(self, password: str) -> bytes:
        return hashlib.scrypt(
            password.encode("utf-8"),
            salt=self._salt,
            n=_SCRYPT_N,
            r=_SCRYPT_R,
            p=_SCRYPT_P,
            dklen=32,
        )

    def login(self, password: str, client: str, user_agent: str | None = None) -> str:
        """Open a session. Returns its token, to be sent back as a cookie.

        Raises:
            TooManyAttempts: The client has to wait before trying again.
            InvalidCredentials: Wrong password, or no password configured.
        """
        self._throttle.check(client)

        expected = self._password_hash or self._dummy_hash
        matches = hmac.compare_digest(self._hash_password(password), expected)
        if not matches or self._password_hash is None:
            self._throttle.failure(client)
            logger.warning("Failed login from %s", client)
            raise InvalidCredentials

        self._throttle.success(client)
        token = secrets.token_urlsafe(32)
        with Session(self._engine) as session:
            self._delete_expired(session)
            session.add(
                AuthSession(
                    token_hash=_sha256(token),
                    created_at=self._clock(),
                    last_seen_at=self._clock(),
                    user_agent=(user_agent or "")[:200] or None,
                )
            )
            session.commit()
        logger.info("Login from %s", client)
        return token

    def authenticate_session(self, token: str) -> Principal | None:
        """Return who a session token belongs to, or None if it is not valid."""
        if not token:
            return None
        now = self._clock()
        with Session(self._engine) as session:
            row = session.exec(
                select(AuthSession).where(AuthSession.token_hash == _sha256(token))
            ).first()
            if row is None:
                return None
            if self._is_expired(row, now):
                session.delete(row)
                session.commit()
                return None
            if now - _aware(row.last_seen_at) >= TOUCH_INTERVAL:
                row.last_seen_at = now
                session.commit()
        return Principal(kind="session", name="web")

    def logout(self, token: str) -> None:
        """Close a session. Unknown tokens are ignored."""
        if not token:
            return
        with Session(self._engine) as session:
            session.exec(
                delete(AuthSession).where(col(AuthSession.token_hash) == _sha256(token))
            )
            session.commit()

    def logout_everywhere(self) -> int:
        """Close every session. Returns how many there were."""
        with Session(self._engine) as session:
            count = len(session.exec(select(AuthSession)).all())
            session.exec(delete(AuthSession))
            session.commit()
        return count

    @staticmethod
    def _is_expired(row: AuthSession, now: datetime) -> bool:
        return (
            now - _aware(row.last_seen_at) > SESSION_IDLE_TIMEOUT
            or now - _aware(row.created_at) > SESSION_MAX_AGE
        )

    def _delete_expired(self, session: Session) -> None:
        now = self._clock()
        for row in session.exec(select(AuthSession)).all():
            if self._is_expired(row, now):
                session.delete(row)

    # -- API keys -------------------------------------------------------------

    def authenticate_key(self, key: str) -> Principal | None:
        """Return who an API key belongs to, or None if it is not valid."""
        if not key:
            return None
        key_hash = _sha256(key)
        # Not a secret-dependent early exit: what is compared are hashes
        for static_hash in self._static_key_hashes:
            if hmac.compare_digest(key_hash, static_hash):
                return Principal(
                    kind="api_key",
                    name="configuration",
                    role=self._static_key_hashes[static_hash],
                )

        now = self._clock()
        with Session(self._engine) as session:
            row = session.exec(
                select(ApiKey).where(ApiKey.key_hash == key_hash)
            ).first()
            if row is None:
                return None
            last_used = row.last_used_at
            if last_used is None or now - _aware(last_used) >= TOUCH_INTERVAL:
                row.last_used_at = now
                session.commit()
            return Principal(kind="api_key", name=row.name)

    def create_key(self, name: str) -> tuple[ApiKey, str]:
        """Create an API key. The key itself is returned only here."""
        key = API_KEY_PREFIX + secrets.token_urlsafe(32)
        with Session(self._engine, expire_on_commit=False) as session:
            row = ApiKey(
                name=name.strip()[:100],
                prefix=key[:API_KEY_VISIBLE_CHARS],
                key_hash=_sha256(key),
                created_at=self._clock(),
            )
            session.add(row)
            session.commit()
        logger.info("API key '%s' (%s…) created", row.name, row.prefix)
        return row, key

    def list_keys(self) -> list[ApiKey]:
        """The keys created at run time, oldest first."""
        with Session(self._engine) as session:
            return list(
                session.exec(select(ApiKey).order_by(col(ApiKey.created_at))).all()
            )

    def revoke_key(self, key_id: UUID) -> bool:
        """Delete an API key. Returns False if there is no such key."""
        with Session(self._engine) as session:
            row = session.get(ApiKey, key_id)
            if row is None:
                return False
            name, prefix = row.name, row.prefix
            session.delete(row)
            session.commit()
        logger.info("API key '%s' (%s…) revoked", name, prefix)
        return True

    @property
    def static_key_count(self) -> int:
        """How many keys come from the configuration."""
        return len(self._static_key_hashes)
