"""Ticket lifecycle rules (pure, no I/O): states, transition table, who may do what."""

from enum import StrEnum

from assetflow.platform.principal import Role


class TicketState(StrEnum):
    NEW = "new"
    TRIAGED = "triaged"
    IN_PROGRESS = "in_progress"
    WAITING = "waiting"
    RESOLVED = "resolved"
    CLOSED = "closed"


class TicketPriority(StrEnum):
    CRITICAL = "critical"
    HIGH = "high"
    MEDIUM = "medium"
    LOW = "low"


class TicketCategory(StrEnum):
    HARDWARE = "hardware"
    SOFTWARE = "software"
    ACCESS = "access"
    NETWORK = "network"
    OTHER = "other"


class CommentVisibility(StrEnum):
    PUBLIC = "public"
    INTERNAL = "internal"


S = TicketState

# The one transition table; the database copy (migration 0005) must equal it.
TRANSITIONS: dict[TicketState, frozenset[TicketState]] = {
    S.NEW: frozenset({S.TRIAGED, S.CLOSED}),
    S.TRIAGED: frozenset({S.IN_PROGRESS, S.CLOSED}),
    S.IN_PROGRESS: frozenset({S.WAITING, S.RESOLVED}),
    S.WAITING: frozenset({S.IN_PROGRESS}),
    S.RESOLVED: frozenset({S.IN_PROGRESS, S.CLOSED}),
    S.CLOSED: frozenset(),
}

# What the requester may do to their own ticket: answer, reopen, accept the fix, cancel.
REQUESTER_TRANSITIONS: frozenset[tuple[TicketState, TicketState]] = frozenset(
    {
        (S.WAITING, S.IN_PROGRESS),
        (S.RESOLVED, S.IN_PROGRESS),
        (S.RESOLVED, S.CLOSED),
        (S.NEW, S.CLOSED),
        (S.TRIAGED, S.CLOSED),
    }
)

STAFF_ROLES = frozenset({Role.ADMIN, Role.TECHNICIAN})
FORMAT = "TKT-{:06d}"


def label(number: int) -> str:
    return FORMAT.format(number)


class IllegalTicketTransitionError(Exception):
    def __init__(self, from_state: TicketState, to_state: TicketState) -> None:
        super().__init__(f"{from_state} -> {to_state}")
        self.from_state = from_state
        self.to_state = to_state
        self.allowed = sorted(TRANSITIONS[from_state])


class TransitionNotPermittedError(Exception):
    """The caller's role may not make this move (e.g. a requester resolving their own ticket)."""


class AssigneeRequiredError(Exception):
    """In-progress work needs an owner."""


class TicketClosedError(Exception):
    """Closed tickets are read-only."""


class FieldForbiddenError(Exception):
    def __init__(self, field: str) -> None:
        super().__init__(field)
        self.field = field


class InvalidReferenceError(Exception):
    def __init__(self, field: str) -> None:
        super().__init__(field)
        self.field = field


def check_transition(from_state: TicketState, to_state: TicketState, role: Role) -> None:
    if to_state not in TRANSITIONS[from_state]:
        raise IllegalTicketTransitionError(from_state, to_state)
    if role in STAFF_ROLES:
        return
    if role is not Role.REQUESTER or (from_state, to_state) not in REQUESTER_TRANSITIONS:
        raise TransitionNotPermittedError
