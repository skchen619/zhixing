"""intake 读路径：报告详情、原件、列表。"""

from __future__ import annotations

import logging
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.audit import log_audit
from app.core.errors import AppError, ErrorCode
from app.core.storage import get_storage
from app.models.domain import Customer
from app.models.intake import (
    ExamReport,
    ExamRevision,
    MetricValue,
)

from .common import (
    _find_job,
    _get_report,
    _iso,
    _job_progress,
    _report_info,
    _revision_detail,
    _revision_info,
)

logger = logging.getLogger("zhixing.intake")

def get_report_detail(db: Session, report_id: str, *, org_id: str) -> dict[str, Any]:
    report = _get_report(db, report_id, org_id=org_id)
    customer = db.get(Customer, report.customer_id)
    revisions = list(
        db.scalars(
            select(ExamRevision)
            .where(ExamRevision.report_id == report.id)
            .order_by(ExamRevision.rev_no)
        ).all()
    )
    current = revisions[-1] if revisions else None
    job = _find_job(db, report)
    return {
        "report": _report_info(report, customer),
        "revisions": [_revision_info(rev, report.effective_revision_id) for rev in revisions],
        "current_revision": (
            _revision_detail(current, report, customer) if current is not None else None
        ),
        "job": _job_progress(job) if job is not None else None,
    }

def open_original(db: Session, report_id: str, *, org_id: str,
                  actor_id: str = "") -> tuple[bytes, str]:
    """读回原件 PDF：本机构可看，跨机构 404；每次查看写审计（谁在什么时候看了哪份原件）。

    不返回原始文件名（可能含客户姓名），统一用 report_id.pdf，避免文件名泄漏 PII。
    """
    report = db.get(ExamReport, report_id)
    if report is None:
        raise AppError(ErrorCode.NOT_FOUND, f"报告不存在: {report_id}", 404)
    if report.org_id != org_id:
        # 越权尝试也留痕：谁尝试看了哪份别家原件（security event），但绝不返回内容
        log_audit(
            db,
            org_id=org_id,
            actor_id=actor_id,
            action="intake.view_original_denied",
            object_type="exam_report",
            object_id=report.id,
            after={"reason": "org_mismatch"},
        )
        db.commit()
        raise AppError(ErrorCode.NOT_FOUND, f"报告不存在: {report_id}", 404)
    try:
        data = get_storage().read_bytes(report.file_key)
    except FileNotFoundError as exc:
        raise AppError(ErrorCode.NOT_FOUND, "原件不存在或已丢失，请重新上传", 404) from exc
    except Exception as exc:  # noqa: BLE001 - 对象存储 403/网络错误不能谎报成"原件丢失"
        raise AppError(
            ErrorCode.STORAGE_UNAVAILABLE,
            "原件存储暂时不可用，请稍后重试或联系管理员",
            503,
        ) from exc
    log_audit(
        db,
        org_id=report.org_id,
        actor_id=actor_id,
        action="intake.view_original",
        object_type="exam_report",
        object_id=report.id,
        after={"bytes": len(data)},
    )
    db.commit()
    return data, f"{report.id}.pdf"

def list_reports(db: Session, *, org_id: str, status: str | None = None, limit: int = 200) -> list[dict[str, Any]]:
    """报告列表（按收到时间倒序）。给 Vue 表格用，避免前端逐条打详情。"""
    stmt = (
        select(ExamReport, Customer)
        .join(Customer, Customer.id == ExamReport.customer_id)
        .where(ExamReport.org_id == org_id)
        .order_by(ExamReport.received_at.desc(), ExamReport.created_at.desc())
        .limit(limit)
    )
    if status:
        stmt = stmt.where(ExamReport.status == status)
    rows = db.execute(stmt).all()
    if not rows:
        return []

    report_ids = [report.id for report, _customer in rows]
    # 一次取全修订，避免每条报告再查一次（列表页是首屏，N+1 很明显）
    revisions = db.scalars(
        select(ExamRevision).where(ExamRevision.report_id.in_(report_ids)).order_by(ExamRevision.rev_no)
    ).all()
    latest: dict[str, ExamRevision] = {}
    for revision in revisions:
        latest[revision.report_id] = revision  # 升序，最后一条就是最新修订
    metric_rows = db.execute(
        select(MetricValue.revision_id, MetricValue.review_status)
        .where(MetricValue.revision_id.in_([rev.id for rev in latest.values()]))
    ).all() if latest else []
    metric_count: dict[str, int] = {}
    pending_count: dict[str, int] = {}
    for revision_id, review_status in metric_rows:
        metric_count[revision_id] = metric_count.get(revision_id, 0) + 1
        if review_status == "pending":
            pending_count[revision_id] = pending_count.get(revision_id, 0) + 1

    items: list[dict[str, Any]] = []
    for report, customer in rows:
        revision = latest.get(report.id)
        items.append({
            "id": report.id,
            "customer_name": customer.name,
            "report_date": _iso(report.report_date),
            "status": report.status,
            "error_code": report.error_code,
            "page_count": report.page_count,
            "metric_count": metric_count.get(revision.id, 0) if revision else 0,
            "pending_review": pending_count.get(revision.id, 0) if revision else 0,
            "revision_id": revision.id if revision else None,
            "revision_status": revision.status if revision else None,
            "created_at": report.created_at.isoformat() if report.created_at else None,
        })
    return items
