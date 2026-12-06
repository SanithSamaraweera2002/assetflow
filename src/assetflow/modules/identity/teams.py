"""Teams: named groups of staff. A ticket may belong to a team; the team hears about it."""

from datetime import datetime
from typing import Any
from uuid import UUID

from pydantic import BaseModel
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from assetflow.modules.audit.api import record as audit
from assetflow.modules.identity.domain import NotFoundError, StaleVersionError
from assetflow.platform.db.uow import UowFactory


class TeamNameTakenError(Exception):
    """Another team in the tenant has this name."""


class InvalidMemberError(Exception):
    """Only active administrators and technicians can be team members."""


class TeamView(BaseModel):
    id: UUID
    name: str
    description: str
    version: int
    member_ids: list[UUID]
    created_at: datetime
    updated_at: datetime


_SELECT = (
    "SELECT t.id, t.name, t.description, t.version, t.created_at, t.updated_at, "
    "coalesce(array_agg(m.user_id ORDER BY m.added_at, m.user_id) "
    "FILTER (WHERE m.user_id IS NOT NULL), '{}') AS members "
    "FROM teams t LEFT JOIN team_members m ON m.team_id = t.id "
)


def _view(row: Any) -> TeamView:
    return TeamView(
        id=row.id,
        name=row.name,
        description=row.description,
        version=row.version,
        member_ids=list(row.members),
        created_at=row.created_at,
        updated_at=row.updated_at,
    )


class TeamService:
    def __init__(self, *, uow_factory: UowFactory) -> None:
        self._uow = uow_factory

    async def list(self, tenant_id: UUID) -> list[TeamView]:
        async with self._uow(tenant_id) as uow:
            rows = (
                await uow.session.execute(
                    text(_SELECT + "GROUP BY t.id ORDER BY lower(t.name) LIMIT 200")
                )
            ).all()
        return [_view(r) for r in rows]

    async def get(self, tenant_id: UUID, team_id: UUID) -> TeamView:
        async with self._uow(tenant_id) as uow:
            return await self._get(uow.session, team_id)

    @staticmethod
    async def _get(session: Any, team_id: UUID) -> TeamView:
        row = (
            await session.execute(
                text(_SELECT + "WHERE t.id = :i GROUP BY t.id"),
                {"i": team_id},
            )
        ).one_or_none()
        if row is None:
            raise NotFoundError
        return _view(row)

    async def create(
        self, tenant_id: UUID, actor_id: UUID, *, name: str, description: str
    ) -> TeamView:
        try:
            async with self._uow(tenant_id) as uow:
                team_id = (
                    await uow.session.execute(
                        text(
                            "INSERT INTO teams (tenant_id, name, description) "
                            "VALUES (:t, :n, :d) RETURNING id"
                        ),
                        {"t": tenant_id, "n": name, "d": description},
                    )
                ).scalar_one()
                await audit(
                    uow.session,
                    tenant_id=tenant_id,
                    actor_id=actor_id,
                    action="team.created",
                    resource_type="team",
                    resource_id=team_id,
                    details={"name": name},
                )
                return await self._get(uow.session, team_id)
        except IntegrityError as exc:
            raise TeamNameTakenError from exc

    async def update(
        self,
        tenant_id: UUID,
        actor_id: UUID,
        team_id: UUID,
        *,
        expected_version: int,
        name: str | None,
        description: str | None,
    ) -> TeamView:
        try:
            async with self._uow(tenant_id) as uow:
                current = await self._get(uow.session, team_id)
                row = (
                    await uow.session.execute(
                        text(
                            "UPDATE teams SET name = coalesce(:n, name), "
                            "description = coalesce(:d, description), version = version + 1, "
                            "updated_at = now() WHERE id = :i AND version = :v RETURNING id"
                        ),
                        {"n": name, "d": description, "i": team_id, "v": expected_version},
                    )
                ).one_or_none()
                if row is None:
                    raise (
                        StaleVersionError if current.version != expected_version else NotFoundError
                    )
                await audit(
                    uow.session,
                    tenant_id=tenant_id,
                    actor_id=actor_id,
                    action="team.updated",
                    resource_type="team",
                    resource_id=team_id,
                    details={
                        "fields": [
                            f
                            for f, v in (("name", name), ("description", description))
                            if v is not None
                        ]
                    },
                )
                return await self._get(uow.session, team_id)
        except IntegrityError as exc:
            raise TeamNameTakenError from exc

    async def delete(self, tenant_id: UUID, actor_id: UUID, team_id: UUID) -> None:
        async with self._uow(tenant_id) as uow:
            result = await uow.session.execute(
                text("DELETE FROM teams WHERE id = :i"), {"i": team_id}
            )
            if not result.rowcount:  # type: ignore[attr-defined]
                raise NotFoundError
            await audit(
                uow.session,
                tenant_id=tenant_id,
                actor_id=actor_id,
                action="team.deleted",
                resource_type="team",
                resource_id=team_id,
            )

    async def add_member(
        self, tenant_id: UUID, actor_id: UUID, team_id: UUID, user_id: UUID
    ) -> TeamView:
        async with self._uow(tenant_id) as uow:
            await self._get(uow.session, team_id)
            eligible = (
                await uow.session.execute(
                    text(
                        "SELECT 1 FROM users WHERE id = :u AND is_active "
                        "AND role IN ('admin', 'technician')"
                    ),
                    {"u": user_id},
                )
            ).first()
            if eligible is None:
                raise InvalidMemberError
            added = await uow.session.execute(
                text(
                    "INSERT INTO team_members (tenant_id, team_id, user_id) VALUES (:t, :k, :u) "
                    "ON CONFLICT DO NOTHING"
                ),
                {"t": tenant_id, "k": team_id, "u": user_id},
            )
            if added.rowcount:  # type: ignore[attr-defined]
                await audit(
                    uow.session,
                    tenant_id=tenant_id,
                    actor_id=actor_id,
                    action="team.member_added",
                    resource_type="team",
                    resource_id=team_id,
                    details={"user_id": str(user_id)},
                )
            return await self._get(uow.session, team_id)

    async def remove_member(
        self, tenant_id: UUID, actor_id: UUID, team_id: UUID, user_id: UUID
    ) -> TeamView:
        async with self._uow(tenant_id) as uow:
            await self._get(uow.session, team_id)
            removed = await uow.session.execute(
                text("DELETE FROM team_members WHERE team_id = :k AND user_id = :u"),
                {"k": team_id, "u": user_id},
            )
            if removed.rowcount:  # type: ignore[attr-defined]
                await audit(
                    uow.session,
                    tenant_id=tenant_id,
                    actor_id=actor_id,
                    action="team.member_removed",
                    resource_type="team",
                    resource_id=team_id,
                    details={"user_id": str(user_id)},
                )
            return await self._get(uow.session, team_id)
