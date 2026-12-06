"""Public interface of the notifications module (all that other layers may import)."""

from assetflow.modules.notifications.service import (
    CONSUMER,
    NotificationService,
    NotificationView,
    messages_for,
)

__all__ = ["CONSUMER", "NotificationService", "NotificationView", "messages_for"]
