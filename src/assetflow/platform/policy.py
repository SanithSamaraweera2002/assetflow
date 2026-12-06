"""Single authorisation table: which roles may perform which action (RBAC + ownership rule)."""

from dataclasses import dataclass
from enum import StrEnum
from uuid import UUID

from assetflow.platform.principal import Principal, Role


class Action(StrEnum):
    ME_READ = "me:read"
    USER_LIST = "user:list"
    USER_READ = "user:read"
    USER_CREATE = "user:create"
    USER_UPDATE = "user:update"
    ME_ASSETS = "me:assets"
    ASSET_LIST = "asset:list"
    ASSET_READ = "asset:read"
    ASSET_CREATE = "asset:create"
    ASSET_UPDATE = "asset:update"
    ASSET_TRANSITION = "asset:transition"
    ASSET_HISTORY = "asset:history"
    ASSET_ASSIGN = "asset:assign"
    ASSET_RETURN = "asset:return"
    ASSIGNMENT_LIST = "assignment:list"
    AUDIT_LIST = "audit:list"
    AUDIT_VERIFY = "audit:verify"
    TICKET_LIST = "ticket:list"
    TICKET_READ = "ticket:read"
    TICKET_CREATE = "ticket:create"
    TICKET_UPDATE = "ticket:update"
    TICKET_TRANSITION = "ticket:transition"
    TICKET_EVENTS = "ticket:events"
    COMMENT_LIST = "comment:list"
    COMMENT_CREATE = "comment:create"
    ATTACHMENT_LIST = "attachment:list"
    ATTACHMENT_CREATE = "attachment:create"
    NOTIFICATION_LIST = "notification:list"
    NOTIFICATION_READ = "notification:read"
    SLA_READ = "sla:read"
    SLA_WRITE = "sla:write"
    REPORT_READ = "report:read"
    REPORT_FINANCE = "report:finance"
    MAINTENANCE_LIST = "maintenance:list"
    MAINTENANCE_WRITE = "maintenance:write"
    SEAT_LIST = "seat:list"
    SEAT_WRITE = "seat:write"
    TEAM_LIST = "team:list"
    TEAM_WRITE = "team:write"
    TRIAGE_READ = "triage:read"
    TRIAGE_DECIDE = "triage:decide"


@dataclass(frozen=True, slots=True)
class Rule:
    roles: frozenset[Role]
    owner_allowed: bool = False  # the subject of the request may act on their own record
    privileged: bool = False  # re-check the user's current state in the DB (revocation)


_ALL = frozenset(Role)
_STAFF_WRITE = frozenset({Role.ADMIN, Role.TECHNICIAN})
_STAFF_READ = frozenset({Role.ADMIN, Role.TECHNICIAN, Role.AUDITOR})
_CAN_RAISE = frozenset({Role.ADMIN, Role.TECHNICIAN, Role.REQUESTER})

RULES: dict[Action, Rule] = {
    Action.ME_READ: Rule(roles=_ALL),
    # Technicians need the directory to assign assets and tickets to people.
    Action.USER_LIST: Rule(roles=_STAFF_READ),
    Action.USER_READ: Rule(roles=_STAFF_READ, owner_allowed=True),
    Action.USER_CREATE: Rule(roles=frozenset({Role.ADMIN}), privileged=True),
    Action.USER_UPDATE: Rule(roles=frozenset({Role.ADMIN}), privileged=True),
    Action.ME_ASSETS: Rule(roles=_ALL),
    # Requesters may read an asset only while they hold it (the service enforces the holder rule).
    Action.ASSET_LIST: Rule(roles=_STAFF_READ),
    Action.ASSET_READ: Rule(roles=_ALL),
    Action.ASSET_CREATE: Rule(roles=_STAFF_WRITE, privileged=True),
    Action.ASSET_UPDATE: Rule(roles=_STAFF_WRITE, privileged=True),
    Action.ASSET_TRANSITION: Rule(roles=_STAFF_WRITE, privileged=True),
    Action.ASSET_HISTORY: Rule(roles=_STAFF_READ),
    Action.ASSET_ASSIGN: Rule(roles=_STAFF_WRITE, privileged=True),
    Action.ASSET_RETURN: Rule(roles=_STAFF_WRITE, privileged=True),
    Action.ASSIGNMENT_LIST: Rule(roles=_STAFF_READ),
    Action.AUDIT_LIST: Rule(roles=frozenset({Role.ADMIN, Role.AUDITOR})),
    Action.AUDIT_VERIFY: Rule(roles=frozenset({Role.ADMIN, Role.AUDITOR})),
    # Requesters act only on their own tickets; the service hides everyone else's (404).
    Action.TICKET_LIST: Rule(roles=_ALL),
    Action.TICKET_READ: Rule(roles=_ALL),
    Action.TICKET_CREATE: Rule(roles=_CAN_RAISE, privileged=True),
    Action.TICKET_UPDATE: Rule(roles=_STAFF_WRITE, privileged=True),
    Action.TICKET_TRANSITION: Rule(roles=_CAN_RAISE, privileged=True),
    Action.TICKET_EVENTS: Rule(roles=_ALL),
    Action.COMMENT_LIST: Rule(roles=_ALL),
    Action.COMMENT_CREATE: Rule(roles=_CAN_RAISE, privileged=True),
    Action.ATTACHMENT_LIST: Rule(roles=_ALL),
    Action.ATTACHMENT_CREATE: Rule(roles=_CAN_RAISE, privileged=True),
    Action.NOTIFICATION_LIST: Rule(roles=_ALL),
    Action.NOTIFICATION_READ: Rule(roles=_ALL),
    Action.SLA_READ: Rule(roles=_STAFF_READ),
    Action.SLA_WRITE: Rule(roles=frozenset({Role.ADMIN}), privileged=True),
    Action.REPORT_READ: Rule(roles=_STAFF_READ),
    # Cost and book value are finance data: technicians do not need them.
    Action.REPORT_FINANCE: Rule(roles=frozenset({Role.ADMIN, Role.AUDITOR})),
    Action.MAINTENANCE_LIST: Rule(roles=_STAFF_READ),
    Action.MAINTENANCE_WRITE: Rule(roles=_STAFF_WRITE, privileged=True),
    Action.SEAT_LIST: Rule(roles=_STAFF_READ),
    Action.SEAT_WRITE: Rule(roles=_STAFF_WRITE, privileged=True),
    Action.TEAM_LIST: Rule(roles=_STAFF_READ),
    Action.TEAM_WRITE: Rule(roles=frozenset({Role.ADMIN}), privileged=True),
    Action.TRIAGE_READ: Rule(roles=_STAFF_READ),
    # Accepting applies the suggestion to the ticket, so it needs the same right as editing it.
    Action.TRIAGE_DECIDE: Rule(roles=_STAFF_WRITE, privileged=True),
}


def can(principal: Principal, action: Action, *, owner_id: UUID | None = None) -> bool:
    rule = RULES[action]
    if principal.role in rule.roles:
        return True
    return rule.owner_allowed and owner_id is not None and owner_id == principal.user_id
