"""Request/response models. Strict, no extra fields; enums and UUIDs relax strictness for JSON."""

from datetime import datetime
from typing import Annotated, Literal, Self
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

from assetflow.modules.identity.api import MAX_PASSWORD_LENGTH, MIN_PASSWORD_LENGTH, UserView
from assetflow.platform.principal import Role

Email = Annotated[
    str,
    StringConstraints(
        strip_whitespace=True,
        to_lower=True,
        min_length=3,
        max_length=254,
        pattern=r"^[^@\s]+@[^@\s]+\.[^@\s]+$",
    ),
]
Slug = Annotated[str, StringConstraints(pattern=r"^[a-z0-9][a-z0-9-]{1,62}$")]
DisplayName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]


class StrictModel(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")


class LoginRequest(StrictModel):
    tenant: Slug
    email: Email
    password: str = Field(min_length=1, max_length=MAX_PASSWORD_LENGTH)


class UserOut(BaseModel):
    id: UUID
    email: str
    display_name: str
    role: Role
    is_active: bool
    version: int
    created_at: datetime
    updated_at: datetime

    @classmethod
    def from_view(cls, view: UserView) -> Self:
        return cls(
            id=view.id,
            email=view.email,
            display_name=view.display_name,
            role=view.role,
            is_active=view.is_active,
            version=view.version,
            created_at=view.created_at,
            updated_at=view.updated_at,
        )


class TokenResponse(BaseModel):
    access_token: str
    token_type: Literal["Bearer"] = "Bearer"  # noqa: S105 - token type label, not a secret
    expires_in: int
    user: UserOut


class UserCreate(StrictModel):
    email: Email
    password: str = Field(min_length=MIN_PASSWORD_LENGTH, max_length=MAX_PASSWORD_LENGTH)
    display_name: DisplayName
    role: Role = Field(strict=False)


class UserUpdate(StrictModel):
    display_name: DisplayName | None = None
    role: Role | None = Field(default=None, strict=False)
    is_active: bool | None = None

    @model_validator(mode="after")
    def _at_least_one(self) -> Self:
        if not self.model_fields_set:
            raise ValueError("provide at least one field to change")
        return self


class UsersQuery(BaseModel):
    model_config = ConfigDict(extra="forbid")

    limit: int = Field(default=50, ge=1, le=200)
    cursor: str | None = Field(default=None, max_length=1024)
    sort: Literal["created_at", "-created_at"] = "created_at"
    role: Role | None = None
    is_active: bool | None = None
