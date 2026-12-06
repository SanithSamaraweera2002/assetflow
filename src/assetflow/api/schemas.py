"""Request/response models. Strict, no extra fields; enums and UUIDs relax strictness for JSON."""

from datetime import date, datetime
from decimal import Decimal
from typing import Annotated, Any, Literal, Self
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

from assetflow.modules.assets.api import AssetState, AssetType, AssetView
from assetflow.modules.identity.api import MAX_PASSWORD_LENGTH, MIN_PASSWORD_LENGTH, UserView
from assetflow.modules.tickets.api import (
    CommentVisibility,
    TicketCategory,
    TicketPriority,
    TicketState,
    TicketView,
)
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


# ---- assets -----------------------------------------------------------------------------------

Tag = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=64)]
AssetName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
Serial = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
Reason = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=500)]
Money = Annotated[Decimal, Field(strict=False, ge=0, max_digits=12, decimal_places=2)]


class AssetCreate(StrictModel):
    type: AssetType = Field(strict=False)
    tag: Tag
    name: AssetName
    serial: Serial | None = None
    purchase_date: date = Field(strict=False)
    purchase_cost: Money
    salvage_value: Money = Decimal(0)
    useful_life_months: int = Field(gt=0, le=600)
    warranty_end: date | None = Field(default=None, strict=False)
    license_seats: int | None = Field(default=None, gt=0, le=1_000_000)

    @model_validator(mode="after")
    def _consistent(self) -> Self:
        if (self.type is AssetType.LICENSE) != (self.license_seats is not None):
            raise ValueError("license_seats is required for licences and not allowed otherwise")
        if self.salvage_value > self.purchase_cost:
            raise ValueError("salvage_value cannot exceed purchase_cost")
        return self


class AssetUpdate(StrictModel):
    name: AssetName | None = None
    serial: Serial | None = None
    warranty_end: date | None = Field(default=None, strict=False)

    @model_validator(mode="after")
    def _at_least_one(self) -> Self:
        if not self.model_fields_set:
            raise ValueError("provide at least one field to change")
        return self


class TransitionRequest(StrictModel):
    to_state: AssetState = Field(strict=False)
    reason: Reason | None = None


class AssignRequest(StrictModel):
    user_id: UUID = Field(strict=False)
    reason: Reason | None = None


class ReturnRequest(StrictModel):
    reason: Reason | None = None


class AssetOut(BaseModel):
    id: UUID
    tag: str
    name: str
    type: AssetType
    state: AssetState
    serial: str | None
    purchase_date: date
    purchase_cost: Decimal
    salvage_value: Decimal
    useful_life_months: int
    warranty_end: date | None
    license_seats: int | None
    assigned_to: UUID | None
    version: int
    created_at: datetime
    updated_at: datetime

    @classmethod
    def from_view(cls, view: AssetView) -> Self:
        return cls.model_validate(view, from_attributes=True)


class HistoryOut(BaseModel):
    id: UUID
    from_state: AssetState | None
    to_state: AssetState
    actor_id: UUID
    reason: str | None
    occurred_at: datetime


class AssignmentOut(BaseModel):
    id: UUID
    asset_id: UUID
    user_id: UUID
    assigned_by: UUID
    assigned_at: datetime
    returned_at: datetime | None


class AssetsQuery(BaseModel):
    model_config = ConfigDict(extra="forbid")

    limit: int = Field(default=50, ge=1, le=200)
    cursor: str | None = Field(default=None, max_length=1024)
    sort: Literal["created_at", "-created_at"] = "created_at"
    state: AssetState | None = None
    type: AssetType | None = None


class PageQuery(BaseModel):
    model_config = ConfigDict(extra="forbid")

    limit: int = Field(default=50, ge=1, le=200)
    cursor: str | None = Field(default=None, max_length=1024)


class AuditQuery(BaseModel):
    model_config = ConfigDict(extra="forbid")

    limit: int = Field(default=50, ge=1, le=200)
    cursor: str | None = Field(default=None, max_length=1024)
    sort: Literal["seq", "-seq"] = "-seq"
    resource_type: str | None = Field(default=None, max_length=50)
    resource_id: str | None = Field(default=None, max_length=100)


class AuditEntryOut(BaseModel):
    seq: int
    id: UUID
    occurred_at: datetime
    actor_id: UUID | None
    action: str
    resource_type: str
    resource_id: str
    details: dict[str, Any]


class VerifyQuery(BaseModel):
    model_config = ConfigDict(extra="forbid")

    from_seq: int = Field(default=1, ge=1)
    to_seq: int | None = Field(default=None, ge=1)


class VerifyOut(BaseModel):
    ok: bool
    checked: int
    first_broken_seq: int | None = None
    reason: str | None = None


# ---- tickets ----------------------------------------------------------------------------------

TicketTitle = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
TicketBody = Annotated[str, StringConstraints(strip_whitespace=True, max_length=10_000)]
CommentBody = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=10_000)
]
Filename = Annotated[
    str, StringConstraints(strip_whitespace=True, pattern=r"^[A-Za-z0-9][A-Za-z0-9._ -]{0,254}$")
]
Sha256 = Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{64}$")]
ALLOWED_CONTENT_TYPES = ("image/png", "image/jpeg", "application/pdf", "text/plain", "text/csv")
MAX_ATTACHMENT_BYTES = 10 * 1024 * 1024


class TicketCreate(StrictModel):
    title: TicketTitle
    description: TicketBody = ""
    category: TicketCategory = Field(default=TicketCategory.OTHER, strict=False)
    priority: TicketPriority | None = Field(default=None, strict=False)
    asset_id: UUID | None = Field(default=None, strict=False)
    requester_id: UUID | None = Field(default=None, strict=False)
    team_id: UUID | None = Field(default=None, strict=False)


class TicketUpdate(StrictModel):
    title: TicketTitle | None = None
    description: TicketBody | None = None
    category: TicketCategory | None = Field(default=None, strict=False)
    priority: TicketPriority | None = Field(default=None, strict=False)
    assignee_id: UUID | None = Field(default=None, strict=False)
    asset_id: UUID | None = Field(default=None, strict=False)
    team_id: UUID | None = Field(default=None, strict=False)

    @model_validator(mode="after")
    def _validate(self) -> Self:
        if not self.model_fields_set:
            raise ValueError("provide at least one field to change")
        for name in ("title", "description", "category", "priority"):
            if name in self.model_fields_set and getattr(self, name) is None:
                raise ValueError(f"{name} cannot be null")
        return self


class TicketTransitionRequest(StrictModel):
    to_state: TicketState = Field(strict=False)
    reason: Reason | None = None


class CommentCreate(StrictModel):
    body: CommentBody
    visibility: CommentVisibility = Field(default=CommentVisibility.PUBLIC, strict=False)


class AttachmentCreate(StrictModel):
    filename: Filename
    content_type: Literal["image/png", "image/jpeg", "application/pdf", "text/plain", "text/csv"]
    size_bytes: int = Field(ge=1, le=MAX_ATTACHMENT_BYTES)
    sha256: Sha256


class TicketsQuery(BaseModel):
    model_config = ConfigDict(extra="forbid")

    limit: int = Field(default=50, ge=1, le=200)
    cursor: str | None = Field(default=None, max_length=1024)
    sort: Literal["created_at", "-created_at"] = "-created_at"
    assignee_id: UUID | None = None
    state: TicketState | None = None
    priority: TicketPriority | None = None
    category: TicketCategory | None = None


class ClockOut(BaseModel):
    target: Literal["response", "resolution"]
    state: Literal["pending", "running", "paused", "stopped"]
    due_at: datetime | None
    remaining_seconds: int
    breached_at: datetime | None


class TicketOut(BaseModel):
    id: UUID
    number: int
    number_label: str
    requester_id: UUID
    assignee_id: UUID | None
    asset_id: UUID | None
    team_id: UUID | None
    title: str
    description: str
    category: TicketCategory
    priority: TicketPriority
    state: TicketState
    resolved_at: datetime | None
    closed_at: datetime | None
    version: int
    created_at: datetime
    updated_at: datetime
    sla: list[ClockOut]

    @classmethod
    def from_view(cls, view: TicketView) -> Self:
        return cls.model_validate(view, from_attributes=True)


class SuggestionOut(BaseModel):
    id: UUID
    ticket_id: UUID
    category: TicketCategory
    priority: TicketPriority
    assignee_id: UUID | None
    confidence: float
    rationale: str
    source: str
    fallback_reason: str | None
    status: str
    created_at: datetime
    decided_at: datetime | None


class TicketEventOut(BaseModel):
    id: UUID
    from_state: TicketState | None
    to_state: TicketState
    actor_id: UUID
    reason: str | None
    occurred_at: datetime


class CommentOut(BaseModel):
    id: UUID
    ticket_id: UUID
    author_id: UUID
    body: str
    visibility: CommentVisibility
    created_at: datetime


class AttachmentOut(BaseModel):
    id: UUID
    ticket_id: UUID
    uploaded_by: UUID
    filename: str
    content_type: str
    size_bytes: int
    sha256: str
    storage_key: str
    created_at: datetime


class NotificationOut(BaseModel):
    id: UUID
    kind: str
    ticket_id: UUID | None
    message: str
    created_at: datetime
    read_at: datetime | None


class NotificationsQuery(BaseModel):
    model_config = ConfigDict(extra="forbid")

    limit: int = Field(default=50, ge=1, le=200)
    cursor: str | None = Field(default=None, max_length=1024)
    unread_only: bool = False


class CalendarIn(StrictModel):
    tz: Annotated[str, StringConstraints(min_length=1, max_length=64)]
    weekly_hours: dict[str, list[list[str]]]
    holidays: list[tuple[date, Annotated[str, StringConstraints(min_length=1, max_length=100)]]] = (
        Field(default_factory=list, strict=False, max_length=400)
    )


class CalendarOut(BaseModel):
    tz: str
    weekly_hours: dict[str, list[list[str]]]
    holidays: list[tuple[date, str]]
    version: int


class PolicyOut(BaseModel):
    priority: Literal["critical", "high", "medium", "low"]
    response_minutes: int = Field(ge=1, le=525_600)
    resolution_minutes: int = Field(ge=1, le=525_600)


class PoliciesIn(StrictModel):
    policies: list[PolicyOut] = Field(min_length=4, max_length=4)


TeamName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]
TeamDescription = Annotated[str, StringConstraints(strip_whitespace=True, max_length=500)]


class TeamCreate(StrictModel):
    name: TeamName
    description: TeamDescription = ""


class TeamUpdate(StrictModel):
    name: TeamName | None = None
    description: TeamDescription | None = None

    @model_validator(mode="after")
    def _something(self) -> Self:
        if not self.model_fields_set:
            raise ValueError("provide at least one field to change")
        return self


class TeamOut(BaseModel):
    id: UUID
    name: str
    description: str
    version: int
    member_ids: list[UUID]
    created_at: datetime
    updated_at: datetime


class MaintenanceOpen(StrictModel):
    kind: Literal["repair", "maintenance", "inspection"]
    description: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=2000)
    ]


class MaintenanceCloseIn(StrictModel):
    outcome: Literal["repaired", "unrepairable"] | None = None
    notes: Annotated[str, StringConstraints(strip_whitespace=True, max_length=2000)] | None = None
    cost: Annotated[Decimal, Field(ge=0, max_digits=12, decimal_places=2)] | None = Field(
        default=None, strict=False
    )


class MaintenanceOut(BaseModel):
    id: UUID
    asset_id: UUID
    kind: Literal["repair", "maintenance", "inspection"]
    description: str
    outcome: str | None
    cost: Decimal | None
    opened_by: UUID
    opened_at: datetime
    closed_by: UUID | None
    closed_at: datetime | None


class SeatAssign(StrictModel):
    user_id: UUID = Field(strict=False)


class SeatOut(BaseModel):
    id: UUID
    user_id: UUID
    assigned_by: UUID
    assigned_at: datetime


class SeatsOut(BaseModel):
    asset_id: UUID
    total: int
    used: int
    holders: list[SeatOut]
