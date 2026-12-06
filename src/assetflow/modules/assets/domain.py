"""Asset lifecycle rules (pure, no I/O): states, the single transition table and its errors."""

from enum import StrEnum


class AssetType(StrEnum):
    LAPTOP = "laptop"
    LICENSE = "license"
    PERIPHERAL = "peripheral"


class AssetState(StrEnum):
    PROCURED = "procured"
    IN_STOCK = "in_stock"
    ASSIGNED = "assigned"
    IN_REPAIR = "in_repair"
    RETIRED = "retired"
    DISPOSED = "disposed"


S = AssetState

# The one transition table; the database copy (migration 0003) must equal it.
TRANSITIONS: dict[AssetState, frozenset[AssetState]] = {
    S.PROCURED: frozenset({S.IN_STOCK, S.RETIRED}),
    S.IN_STOCK: frozenset({S.ASSIGNED, S.IN_REPAIR, S.RETIRED}),
    S.ASSIGNED: frozenset({S.IN_STOCK, S.IN_REPAIR}),
    S.IN_REPAIR: frozenset({S.IN_STOCK, S.RETIRED}),
    S.RETIRED: frozenset({S.DISPOSED}),
    S.DISPOSED: frozenset(),
}

ASSIGNABLE_TYPES = frozenset({AssetType.LAPTOP, AssetType.PERIPHERAL})


class IllegalTransitionError(Exception):
    def __init__(self, from_state: AssetState, to_state: AssetState) -> None:
        super().__init__(f"{from_state} -> {to_state}")
        self.from_state = from_state
        self.to_state = to_state
        self.allowed = sorted(TRANSITIONS[from_state])


class UseAssignmentCommandError(Exception):
    """Moving into or out of `assigned` must go through the assignment commands."""


class AssetTagTakenError(Exception):
    """Another asset in the tenant already has this tag (case-insensitive)."""


class AssetNotAssignableError(Exception):
    """Licences are seat-based and cannot be assigned as a whole asset."""


class InvalidAssigneeError(Exception):
    """The assignee does not exist in this tenant or is deactivated."""


def check_transition(from_state: AssetState, to_state: AssetState) -> None:
    if to_state not in TRANSITIONS[from_state]:
        raise IllegalTransitionError(from_state, to_state)
    if to_state is S.ASSIGNED or (from_state is S.ASSIGNED and to_state is S.IN_STOCK):
        raise UseAssignmentCommandError
