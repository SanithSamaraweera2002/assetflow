"""Triage rules (pure, no I/O): redaction, the output validator and the keyword fallback.

Ticket text is untrusted. Nothing here lets text change behaviour: it is only ever *data* that is
redacted, length-capped and classified, and every proposal, whoever made it, must pass `validate`.
"""

import re
from collections.abc import Sequence
from dataclasses import dataclass
from enum import StrEnum
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, ValidationError


class Category(StrEnum):
    HARDWARE = "hardware"
    SOFTWARE = "software"
    ACCESS = "access"
    NETWORK = "network"
    OTHER = "other"


class Priority(StrEnum):
    CRITICAL = "critical"
    HIGH = "high"
    MEDIUM = "medium"
    LOW = "low"


MAX_TEXT = 2_000  # characters of ticket text sent to a model
MAX_RATIONALE = 300


@dataclass(frozen=True, slots=True)
class Candidate:
    """A person who could take the ticket, with how many open tickets they already hold."""

    id: UUID
    open_tickets: int


@dataclass(frozen=True, slots=True)
class TicketText:
    title: str
    description: str


class RawProposal(BaseModel):
    """What a provider returns. Strict and closed: unknown fields or wrong types are rejected."""

    model_config = ConfigDict(extra="forbid", strict=True)

    category: str
    priority: str
    assignee_id: str | None = None
    confidence: float
    rationale: str = Field(max_length=2_000)


@dataclass(frozen=True, slots=True)
class Proposal:
    category: Category
    priority: Priority
    assignee_id: UUID | None
    confidence: float
    rationale: str


class GuardrailViolationError(Exception):
    """A provider's answer failed validation; the reason is a short stable code."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


# ---- redaction ----------------------------------------------------------------------------------

_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+"), "[email]"),
    (re.compile(r"\b(?:[0-9A-Fa-f]{2}[:-]){5}[0-9A-Fa-f]{2}\b"), "[mac]"),
    (re.compile(r"\b(?:\d{1,3}\.){3}\d{1,3}\b"), "[ip]"),
    (re.compile(r"(?<!\w)\+?\d[\d\s().-]{7,}\d\b"), "[phone]"),
    (
        re.compile(r"\b(?:s/?n|serial(?: number| no\.?)?)\s*[:#]?\s*[A-Za-z0-9-]{5,}", re.I),
        "[serial]",
    ),
)
# Text that looks like our own prompt scaffolding must not be able to close the data block.
_FENCE = re.compile(r"<<<|>>>|</?ticket[^>]*>", re.I)
_CONTROL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f]")


def redact(text: str) -> str:
    """Replace contact details and device identifiers with placeholders."""
    for pattern, placeholder in _PATTERNS:
        text = pattern.sub(placeholder, text)
    return text


def sanitise(text: str, limit: int = MAX_TEXT) -> str:
    """Redact, remove control characters and prompt delimiters, and cap the length."""
    cleaned = _CONTROL.sub(" ", _FENCE.sub(" ", redact(text)))
    return cleaned[:limit]


def prepare(ticket: TicketText) -> TicketText:
    return TicketText(title=sanitise(ticket.title, 300), description=sanitise(ticket.description))


# ---- validation ---------------------------------------------------------------------------------


def validate(raw: dict[str, object], candidates: Sequence[Candidate], threshold: float) -> Proposal:
    """Turn a provider's answer into a proposal or raise `GuardrailViolationError`.

    The assignee must be one of the people the code offered; the model cannot invent one. A
    confidence below the threshold is refused rather than shown.
    """
    try:
        parsed = RawProposal.model_validate(raw)
    except ValidationError:
        raise GuardrailViolationError("schema") from None
    try:
        category, priority = Category(parsed.category), Priority(parsed.priority)
    except ValueError:
        raise GuardrailViolationError("enum") from None
    if not 0.0 <= parsed.confidence <= 1.0:
        raise GuardrailViolationError("confidence_range")
    if parsed.confidence < threshold:
        raise GuardrailViolationError("low_confidence")
    assignee: UUID | None = None
    if parsed.assignee_id is not None:
        try:
            assignee = UUID(parsed.assignee_id)
        except ValueError:
            raise GuardrailViolationError("assignee") from None
        if assignee not in {c.id for c in candidates}:
            raise GuardrailViolationError("assignee")
    rationale = _CONTROL.sub(" ", parsed.rationale).strip()[:MAX_RATIONALE]
    return Proposal(category, priority, assignee, round(parsed.confidence, 2), rationale)


# ---- keyword fallback ---------------------------------------------------------------------------

_CATEGORY_WORDS: dict[Category, tuple[str, ...]] = {
    Category.NETWORK: (
        "wifi",
        "wi-fi",
        "network",
        "vpn",
        "internet",
        "ethernet",
        "dns",
        "router",
        "switch",
        "connection",
        "firewall",
    ),
    Category.ACCESS: (
        "password",
        "login",
        "log in",
        "locked out",
        "account",
        "permission",
        "access",
        "mfa",
        "2fa",
        "reset",
        "sso",
    ),
    Category.HARDWARE: (
        "laptop",
        "screen",
        "monitor",
        "keyboard",
        "mouse",
        "battery",
        "printer",
        "dock",
        "charger",
        "broken",
        "cracked",
        "hardware",
        "headset",
        "phone",
    ),
    Category.SOFTWARE: (
        "install",
        "software",
        "licence",
        "license",
        "crash",
        "error",
        "update",
        "app",
        "excel",
        "outlook",
        "teams",
        "browser",
        "slow",
    ),
}
_CRITICAL = ("outage", "ransomware", "breach", "data loss", "everyone", "all users", "production")
_HIGH = ("urgent", "cannot work", "can't work", "unable to work", "down", "blocked", "asap")
_LOW = ("question", "how do i", "request", "when you can", "nice to have", "minor")


def _hits(text: str, words: tuple[str, ...]) -> int:
    return sum(1 for w in words if w in text)


def rules_proposal(ticket: TicketText, candidates: Sequence[Candidate]) -> Proposal:
    """Deterministic keyword classifier: always available, and the baseline an LLM must beat."""
    text = f"{ticket.title} {ticket.description}".lower()
    scores = {c: _hits(text, w) for c, w in _CATEGORY_WORDS.items()}
    best = max(scores, key=lambda c: scores[c])
    category = best if scores[best] else Category.OTHER
    if _hits(text, _CRITICAL):
        priority = Priority.CRITICAL
    elif _hits(text, _HIGH):
        priority = Priority.HIGH
    elif _hits(text, _LOW):
        priority = Priority.LOW
    else:
        priority = Priority.MEDIUM
    confidence = 0.4 if category is Category.OTHER else min(0.55 + 0.1 * scores[best], 0.85)
    ordered = sorted(candidates, key=lambda c: (c.open_tickets, str(c.id)))
    assignee = ordered[0].id if ordered else None
    rationale = (
        f"Keyword match for {category.value}"
        if category is not Category.OTHER
        else "No category keywords matched"
    )
    return Proposal(category, priority, assignee, round(confidence, 2), rationale)
