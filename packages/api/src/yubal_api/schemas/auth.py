"""Authentication schemas."""

from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, Field


class AuthStatus(BaseModel):
    """What a client needs to know to get in."""

    auth_enabled: bool = Field(
        description="Whether requests need a session or an API key"
    )
    password_configured: bool = Field(
        description="Whether there is a password to log in with"
    )
    authenticated: bool = Field(description="Whether this very request would be let in")
    method: Literal["session", "api_key"] | None = Field(
        default=None, description="How this request proved who it comes from"
    )


class LoginRequest(BaseModel):
    """Password login."""

    password: str = Field(min_length=1, max_length=1024)


class ApiKeyInfo(BaseModel):
    """An API key, without the key itself."""

    id: UUID
    name: str
    prefix: str
    created_at: datetime
    last_used_at: datetime | None


class ApiKeyList(BaseModel):
    """The API keys of the server."""

    items: list[ApiKeyInfo]
    configured_keys: int = Field(
        description="Keys given in the configuration, which cannot be revoked here"
    )


class ApiKeyCreateRequest(BaseModel):
    """A new API key."""

    name: str = Field(min_length=1, max_length=100)


class ApiKeyCreated(ApiKeyInfo):
    """A new API key. The only time the key itself is sent."""

    key: str
