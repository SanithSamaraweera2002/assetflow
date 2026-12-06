"""Public interface of the assets module (all that other layers may import)."""

from assetflow.modules.assets.domain import (
    TRANSITIONS,
    AssetNotAssignableError,
    AssetState,
    AssetTagTakenError,
    AssetType,
    IllegalTransitionError,
    InvalidAssigneeError,
    UseAssignmentCommandError,
)
from assetflow.modules.assets.service import (
    AssetService,
    AssetView,
    AssignmentView,
    HistoryView,
    NewAsset,
    Outcome,
)

__all__ = [
    "TRANSITIONS",
    "AssetNotAssignableError",
    "AssetService",
    "AssetState",
    "AssetTagTakenError",
    "AssetType",
    "AssetView",
    "AssignmentView",
    "HistoryView",
    "IllegalTransitionError",
    "InvalidAssigneeError",
    "NewAsset",
    "Outcome",
    "UseAssignmentCommandError",
]
