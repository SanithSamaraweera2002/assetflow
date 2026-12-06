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


@dataclass(frozen=True, slots=True)
class Rule:
    roles: frozenset[Role]
    owner_allowed: bool = False  # the subject of the request may act on their own record
    privileged: bool = False  # re-check the user's current state in the DB (revocation)


_ALL = frozenset(Role)

RULES: dict[Action, Rule] = {
    Action.ME_READ: Rule(roles=_ALL),
    Action.USER_LIST: Rule(roles=frozenset({Role.ADMIN, Role.AUDITOR})),
    Action.USER_READ: Rule(roles=frozenset({Role.ADMIN, Role.AUDITOR}), owner_allowed=True),
    Action.USER_CREATE: Rule(roles=frozenset({Role.ADMIN}), privileged=True),
    Action.USER_UPDATE: Rule(roles=frozenset({Role.ADMIN}), privileged=True),
}


def can(principal: Principal, action: Action, *, owner_id: UUID | None = None) -> bool:
    rule = RULES[action]
    if principal.role in rule.roles:
        return True
    return rule.owner_allowed and owner_id is not None and owner_id == principal.user_id
