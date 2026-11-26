"""intake 业务服务 facade。

实现按用例拆在 common / reads / lifecycle / review / dashboard；router、scripts、tests
继续 `from app.modules.intake import service`，不感知内部拆分。
"""
from __future__ import annotations

from .common import _metric_source_positions
from .constants import ALLOWED_BASIC_PATCH, GENDER_VALUES, JOB_DONE_STATUSES, RETRYABLE_ERROR_CODES
from .dashboard import metrics_summary
from .lifecycle import create_report, delete_report, reparse_report
from .reads import get_report_detail, list_reports, open_original
from .review import confirm_basic, confirm_effective, review_metrics

__all__ = [
    "ALLOWED_BASIC_PATCH",
    "GENDER_VALUES",
    "RETRYABLE_ERROR_CODES",
    "JOB_DONE_STATUSES",
    "create_report",
    "delete_report",
    "get_report_detail",
    "confirm_basic",
    "review_metrics",
    "confirm_effective",
    "metrics_summary",
    "list_reports",
    "reparse_report",
    "open_original",
    "_metric_source_positions",
]
