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


@dataclass(frozen=True, slots=True)
class Rule:
    roles: frozenset[Role]
    owner_allowed: bool = False  # the subject of the request may act on their own record
    privileged: bool = False  # re-check the user's current state in the DB (revocation)


_ALL = frozenset(Role)
_STAFF_WRITE = frozenset({Role.ADMIN, Role.TECHNICIAN})
_STAFF_READ = frozenset({Role.ADMIN, Role.TECHNICIAN, Role.AUDITOR})

RULES: dict[Action, Rule] = {
    Action.ME_READ: Rule(roles=_ALL),
    Action.USER_LIST: Rule(roles=frozenset({Role.ADMIN, Role.AUDITOR})),
    Action.USER_READ: Rule(roles=frozenset({Role.ADMIN, Role.AUDITOR}), owner_allowed=True),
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
}


def can(principal: Principal, action: Action, *, owner_id: UUID | None = None) -> bool:
    rule = RULES[action]
    if principal.role in rule.roles:
        return True
    return rule.owner_allowed and owner_id is not None and owner_id == principal.user_id
