"""The authenticated caller, shared by the HTTP layer, policy and modules."""

from dataclasses import dataclass
from enum import StrEnum
from uuid import UUID


class Role(StrEnum):
    ADMIN = "admin"
    TECHNICIAN = "technician"
    REQUESTER = "requester"
    AUDITOR = "auditor"


@dataclass(frozen=True, slots=True)
class Principal:
    user_id: UUID
    tenant_id: UUID
    role: Role
    token_version: int
