"""intake 看板统计。"""

from __future__ import annotations

import logging
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.intake import (
    REPORT_EFFECTIVE,
    REPORT_FAILED,
    REPORT_REVIEWING,
    ExamReport,
    ExamRevision,
    MetricValue,
)

logger = logging.getLogger("zhixing.intake")


def metrics_summary(db: Session, org_id: str) -> dict[str, Any]:
    """指标异常分布 / 采纳率 / 低置信度待审数。骨架期在 Python 里聚合（数据量小、可读性高）。"""
    reports = list(db.scalars(select(ExamReport).where(ExamReport.org_id == org_id)).all())
    report_ids = [report.id for report in reports]
    revisions = (
        list(db.scalars(select(ExamRevision).where(ExamRevision.report_id.in_(report_ids))).all())
        if report_ids else []
    )
    revision_ids = [revision.id for revision in revisions]
    metrics = (
        list(db.scalars(select(MetricValue).where(MetricValue.revision_id.in_(revision_ids))).all())
        if revision_ids else []
    )

    judgment_counts = {"normal": 0, "high": 0, "low": 0, "unknown": 0}
    review_counts = {"pending": 0, "adopted": 0, "corrected": 0}
    low_confidence_pending = 0
    abnormal_counter: dict[str, dict[str, Any]] = {}
    for metric in metrics:
        judgment_counts[metric.judgment] = judgment_counts.get(metric.judgment, 0) + 1
        review_counts[metric.review_status] = review_counts.get(metric.review_status, 0) + 1
        if metric.review_status == "pending" and metric.confidence < 0.6:
            low_confidence_pending += 1
        if metric.judgment in ("high", "low"):
            bucket = abnormal_counter.setdefault(
                metric.metric_code,
                {"metric_code": metric.metric_code, "name_cn": metric.name_cn, "count": 0},
            )
            bucket["count"] += 1

    reviewed = review_counts["adopted"] + review_counts["corrected"]
    total = len(metrics)
    revision_status_counts: dict[str, int] = {}
    for revision in revisions:
        revision_status_counts[revision.status] = revision_status_counts.get(revision.status, 0) + 1

    return {
        "reports": {
            "total": len(reports),
            "effective": sum(1 for report in reports if report.status == REPORT_EFFECTIVE),
            "reviewing": sum(1 for report in reports if report.status == REPORT_REVIEWING),
            "failed": sum(1 for report in reports if report.status == REPORT_FAILED),
        },
        "revisions": {"total": len(revisions), "by_status": revision_status_counts},
        "metrics": {
            "total": total,
            "pending_review": review_counts["pending"],
            "adopted": review_counts["adopted"],
            "corrected": review_counts["corrected"],
            "adoption_rate": round(reviewed / total, 4) if total else 0.0,
            "low_confidence_pending": low_confidence_pending,
        },
        "judgment": judgment_counts,
        "top_abnormal": sorted(abnormal_counter.values(), key=lambda row: row["count"], reverse=True)[:5],
    }
