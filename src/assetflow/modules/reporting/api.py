"""Public interface of the reporting module (the only part other modules may import)."""

from assetflow.modules.reporting.service import (
    Depreciation,
    DepreciationRow,
    MttrRow,
    ReportService,
    SlaRow,
    StateCount,
    UtilisationRow,
    VolumePoint,
    WarrantyBucket,
    WarrantyForecast,
    book_value,
    months_elapsed,
)

__all__ = [
    "Depreciation",
    "DepreciationRow",
    "MttrRow",
    "ReportService",
    "SlaRow",
    "StateCount",
    "UtilisationRow",
    "VolumePoint",
    "WarrantyBucket",
    "WarrantyForecast",
    "book_value",
    "months_elapsed",
]
