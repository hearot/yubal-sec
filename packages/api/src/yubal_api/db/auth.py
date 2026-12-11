"""Database models for authentication: login sessions and API keys.

Neither table holds a secret: only the SHA-256 of each token is stored, so a
copy of the database does not let anyone in.
"""

from datetime import UTC, datetime
from uuid import UUID, uuid4

from sqlmodel import Field, SQLModel


def _now() -> datetime:
    return datetime.now(UTC)


class AuthSession(SQLModel, table=True):
    """A browser logged in with the password."""

    __tablename__ = "auth_sessions"

    id: UUID = Field(default_factory=uuid4, primary_key=True)
    token_hash: str = Field(unique=True, index=True, max_length=64)
    created_at: datetime = Field(default_factory=_now)
    last_seen_at: datetime = Field(default_factory=_now)
    user_agent: str | None = Field(default=None, max_length=200)


class ApiKey(SQLModel, table=True):
    """A key for a program: the browser extension, a bot, a script."""

    __tablename__ = "api_keys"

    id: UUID = Field(default_factory=uuid4, primary_key=True)
    name: str = Field(max_length=100)
    # The first characters of the key, to tell keys apart in the interface
    prefix: str = Field(max_length=16)
    key_hash: str = Field(unique=True, index=True, max_length=64)
    created_at: datetime = Field(default_factory=_now)
    last_used_at: datetime | None = Field(default=None)
