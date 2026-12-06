"""Public interface of the tickets module (all that other layers may import)."""

from assetflow.modules.tickets.domain import (
    TRANSITIONS,
    AssigneeRequiredError,
    CommentVisibility,
    FieldForbiddenError,
    IllegalTicketTransitionError,
    InvalidReferenceError,
    TicketCategory,
    TicketClosedError,
    TicketPriority,
    TicketState,
    TransitionNotPermittedError,
)
from assetflow.modules.tickets.service import (
    AttachmentView,
    CommentView,
    NewAttachment,
    NewTicket,
    Outcome,
    TicketEventView,
    TicketService,
    TicketView,
    ticket_brief,
)

__all__ = [
    "TRANSITIONS",
    "AssigneeRequiredError",
    "AttachmentView",
    "CommentView",
    "CommentVisibility",
    "FieldForbiddenError",
    "IllegalTicketTransitionError",
    "InvalidReferenceError",
    "NewAttachment",
    "NewTicket",
    "Outcome",
    "TicketCategory",
    "TicketClosedError",
    "TicketEventView",
    "TicketPriority",
    "TicketService",
    "TicketState",
    "TicketView",
    "TransitionNotPermittedError",
    "ticket_brief",
]
