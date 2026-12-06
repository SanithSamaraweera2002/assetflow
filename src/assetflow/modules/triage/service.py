"""Triage use cases: propose a classification for a new ticket, then let a person decide.

A suggestion never changes a ticket by itself. Provider failures and guardrail violations fall
back to the keyword rules, so creating a ticket is never blocked by the model.
"""

from dataclasses import dataclass
from datetime import datetime
from typing import Any
from uuid import UUID

import structlog
from pydantic import BaseModel
from sqlalchemy import text

from assetflow.modules.audit.api import record as audit
from assetflow.modules.identity.api import NotFoundError
from assetflow.modules.triage.domain import (
    Candidate,
    Category,
    GuardrailViolationError,
    Priority,
    Proposal,
    TicketText,
    prepare,
    rules_proposal,
    validate,
)
from assetflow.modules.triage.providers import ProviderError, ProviderResult, TriageProvider
from assetflow.platform.db.uow import UowFactory
from assetflow.platform.metrics import METRICS

log = structlog.get_logger()

CONSUMER = "triage"
MAX_CANDIDATES = 20


class AlreadyDecidedError(Exception):
    """The suggestion was already accepted or rejected."""


class SuggestionView(BaseModel):
    id: UUID
    ticket_id: UUID
    category: Category
    priority: Priority
    assignee_id: UUID | None
    confidence: float
    rationale: str
    source: str
    fallback_reason: str | None
    status: str
    created_at: datetime
    decided_at: datetime | None


@dataclass(frozen=True, slots=True)
class _Outcome:
    proposal: Proposal
    source: str
    fallback_reason: str | None
    result: ProviderResult | None


_COLUMNS = (
    "id, ticket_id, category::text AS category, priority::text AS priority, assignee_id, "
    "confidence::float8 AS confidence, rationale, source, fallback_reason, status, "
    "created_at, decided_at"
)


_DECIDE = (
    "UPDATE triage_suggestions SET status = :s, decided_by = :u, decided_at = now() "  # noqa: S608
    f"WHERE ticket_id = :i AND status = 'pending' RETURNING {_COLUMNS}"  # nosec B608
)


def _view(row: Any) -> SuggestionView:
    return SuggestionView(
        id=row.id,
        ticket_id=row.ticket_id,
        category=Category(row.category),
        priority=Priority(row.priority),
        assignee_id=row.assignee_id,
        confidence=row.confidence,
        rationale=row.rationale,
        source=row.source,
        fallback_reason=row.fallback_reason,
        status=row.status,
        created_at=row.created_at,
        decided_at=row.decided_at,
    )


class TriageService:
    def __init__(
        self,
        *,
        uow_factory: UowFactory,
        provider: TriageProvider | None,
        confidence_threshold: float,
    ) -> None:
        self._uow = uow_factory
        self._provider = provider
        self._threshold = confidence_threshold

    async def aclose(self) -> None:
        close = getattr(self._provider, "aclose", None)
        if close is not None:
            await close()

    async def _decide(self, ticket: TicketText, candidates: list[Candidate]) -> _Outcome:
        prepared = prepare(ticket)  # redaction happens here, before anything leaves the process
        if self._provider is None:
            return _Outcome(rules_proposal(prepared, candidates), "rules", None, None)
        try:
            result = await self._provider.propose(prepared, candidates)
            proposal = validate(result.raw, candidates, self._threshold)
            return _Outcome(proposal, "llm", None, result)
        except ProviderError as exc:
            reason = exc.reason
        except GuardrailViolationError as exc:
            reason = f"guardrail_{exc.reason}"
        log.warning("triage_fallback", reason=reason)
        return _Outcome(rules_proposal(prepared, candidates), "rules_fallback", reason[:100], None)

    async def suggest(self, tenant_id: UUID, ticket_id: UUID, event_id: UUID) -> bool:
        """Store one suggestion for a new ticket. Safe to repeat: a second delivery is a no-op."""
        async with self._uow(tenant_id) as uow:
            ticket = (
                await uow.session.execute(
                    text(
                        "SELECT title, description, state::text AS state FROM tickets WHERE id=:i"
                    ),
                    {"i": ticket_id},
                )
            ).one_or_none()
            if ticket is None or ticket.state != "new":
                return False  # already handled by a person
            seen = (
                await uow.session.execute(
                    text("SELECT 1 FROM triage_suggestions WHERE ticket_id = :i"), {"i": ticket_id}
                )
            ).first()
            if seen is not None:
                return False
            rows = (
                await uow.session.execute(
                    text(
                        "SELECT u.id, count(t.id) FILTER "
                        "(WHERE t.state NOT IN ('resolved', 'closed'))::int AS n "
                        "FROM users u LEFT JOIN tickets t ON t.assignee_id = u.id "
                        "WHERE u.is_active AND u.role = 'technician' "
                        "GROUP BY u.id ORDER BY n, u.id LIMIT :lim"
                    ),
                    {"lim": MAX_CANDIDATES},
                )
            ).all()
        candidates = [Candidate(r.id, r.n) for r in rows]
        outcome = await self._decide(TicketText(ticket.title, ticket.description), candidates)
        proposal, result = outcome.proposal, outcome.result
        async with self._uow(tenant_id) as uow:
            claimed = await uow.session.execute(
                text(
                    "INSERT INTO processed_events (consumer, event_id, tenant_id) "
                    "VALUES (:c, :e, :t) ON CONFLICT DO NOTHING"
                ),
                {"c": CONSUMER, "e": event_id, "t": tenant_id},
            )
            if not claimed.rowcount:  # type: ignore[attr-defined]
                return False
            stored = await uow.session.execute(
                text(
                    "INSERT INTO triage_suggestions (tenant_id, ticket_id, category, priority, "
                    "assignee_id, confidence, rationale, source, fallback_reason, model, "
                    "latency_ms, tokens_in, tokens_out) VALUES (:t, :tk, :cat, :pri, :a, :conf, "
                    ":r, :src, :fb, :m, :lat, :ti, :to) ON CONFLICT (ticket_id) DO NOTHING"
                ),
                {
                    "t": tenant_id,
                    "tk": ticket_id,
                    "cat": proposal.category.value,
                    "pri": proposal.priority.value,
                    "a": proposal.assignee_id,
                    "conf": proposal.confidence,
                    "r": proposal.rationale,
                    "src": outcome.source,
                    "fb": outcome.fallback_reason,
                    "m": result.model if result else None,
                    "lat": result.latency_ms if result else None,
                    "ti": result.tokens_in if result else None,
                    "to": result.tokens_out if result else None,
                },
            )
            created = bool(stored.rowcount)  # type: ignore[attr-defined]
        if created:
            METRICS.triage_suggestions.labels(outcome.source).inc()
        return created

    async def get(self, tenant_id: UUID, ticket_id: UUID) -> SuggestionView:
        async with self._uow(tenant_id) as uow:
            row = (
                await uow.session.execute(
                    text(f"SELECT {_COLUMNS} FROM triage_suggestions WHERE ticket_id = :i"),  # noqa: S608  # nosec B608
                    {"i": ticket_id},
                )
            ).one_or_none()
        if row is None:
            raise NotFoundError
        return _view(row)

    async def decide(
        self, tenant_id: UUID, actor_id: UUID, ticket_id: UUID, *, accepted: bool
    ) -> SuggestionView:
        """Record the human decision. Only a pending suggestion can be decided, once."""
        status = "accepted" if accepted else "rejected"
        async with self._uow(tenant_id) as uow:
            row = (
                await uow.session.execute(
                    text(_DECIDE),
                    {"s": status, "u": actor_id, "i": ticket_id},
                )
            ).one_or_none()
            if row is None:
                exists = (
                    await uow.session.execute(
                        text("SELECT 1 FROM triage_suggestions WHERE ticket_id = :i"),
                        {"i": ticket_id},
                    )
                ).first()
                raise AlreadyDecidedError if exists else NotFoundError
            await audit(
                uow.session,
                tenant_id=tenant_id,
                actor_id=actor_id,
                action=f"triage.{status}",
                resource_type="ticket",
                resource_id=ticket_id,
                details={"suggestion_id": str(row.id), "source": row.source},
            )
            return _view(row)
