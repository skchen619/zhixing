"""intake 共享查询、展示与快照 helper。依赖 models/core/rules/extractor，不反向依赖业务模块。"""

from __future__ import annotations

import datetime as dt
import json
import logging
import re
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.errors import AppError, ErrorCode
from app.core.storage import get_storage
from app.models.base import utcnow
from app.models.domain import Customer
from app.models.intake import (
    REV_CONFIRMED,
    REV_EFFECTIVE,
    ExamReport,
    ExamRevision,
)
from app.models.ops import JOB_QUEUED, JOB_RUNNING, Job, JobStage
from app.modules.intake import rules
from app.modules.intake.extractor import load_spec_map

from .constants import JOB_DONE_STATUSES

logger = logging.getLogger("zhixing.intake")


def _find_report_by_sha(db: Session, org_id: str, sha256: str) -> ExamReport | None:
    return db.scalar(
        select(ExamReport).where(ExamReport.org_id == org_id, ExamReport.file_sha256 == sha256)
    )

def _find_job(db: Session, report: ExamReport) -> Job | None:
    return db.scalar(
        select(Job)
        .where(Job.related_type == "exam_report", Job.related_id == report.id)
        .order_by(Job.created_at.desc())
        .limit(1)
    )

def _ensure_no_active_parse(db: Session, report: ExamReport) -> None:
    """worker 正在解析/排队时，人工不能推进门禁，否则会被 handle_extract 写回 extracted。"""
    job = _find_job(db, report)
    if job is not None and job.status in {JOB_QUEUED, JOB_RUNNING}:
        raise AppError(
            ErrorCode.INVALID_STATE,
            "解析任务正在排队或执行中，请等待完成后再操作",
            409,
        )

def _get_report(db: Session, report_id: str, *, org_id: str) -> ExamReport:
    report = db.get(ExamReport, report_id)
    if report is None or report.org_id != org_id:
        # 跨机构与不存在返回同一形状：不泄露「这个 id 存在」
        raise AppError(ErrorCode.NOT_FOUND, f"报告不存在: {report_id}", 404)
    return report

def _latest_revision(db: Session, report: ExamReport) -> ExamRevision | None:
    return db.scalar(
        select(ExamRevision)
        .where(ExamRevision.report_id == report.id)
        .order_by(ExamRevision.rev_no.desc())
        .limit(1)
    )

def _coerce_date(value: dt.date | dt.datetime | str | None) -> dt.date | None:
    if value is None or value == "":
        return None
    if isinstance(value, dt.datetime):
        return value.date()
    if isinstance(value, dt.date):
        return value
    parsed = rules.parse_date(str(value))
    if parsed is None:
        raise AppError(ErrorCode.VALIDATION_FAILED, f"日期格式无法识别: {value}")
    return parsed

def _iso(value: dt.date | dt.datetime | None) -> str | None:
    return value.isoformat() if value is not None else None

def _report_info(report: ExamReport, customer: Customer | None) -> dict[str, Any]:
    return {
        "id": report.id,
        "customer_id": report.customer_id,
        "customer_name": customer.name if customer is not None else "",
        "status": report.status,
        "report_date": report.report_date,
        "source_system": report.source_system,
        "file_sha256": report.file_sha256,
        "page_count": report.page_count,
        "effective_revision_id": report.effective_revision_id,
        "error_code": report.error_code,
        "received_at": report.received_at,
        "created_at": report.created_at,
    }

def _revision_info(revision: ExamRevision, effective_revision_id: str | None) -> dict[str, Any]:
    return {
        "id": revision.id,
        "rev_no": revision.rev_no,
        "status": revision.status,
        "created_by": revision.created_by,
        "confirmed_by": revision.confirmed_by,
        "confirmed_at": revision.confirmed_at,
        "extractor_version": revision.extractor_version,
        "metric_count": len(revision.metrics),
        "is_effective": revision.id == effective_revision_id,
    }

def _metric_source_positions(report: ExamReport, revision: ExamRevision) -> dict[str, tuple[int, int]]:
    """按 source_quote 在原文中的位置给指标排序，保证和 PDF 从上到下顺序一致。

    关系表原来按 metric_code 排序，前端就成了字母序（ALT/AST/BMI...），和报告里的
    01/02/03 顺序对不上。这里不新增字段，直接用已经保存的 raw_text + source_quote 还原顺序。
    """
    if not report.raw_text_key:
        return {}
    try:
        raw = json.loads(get_storage().read_bytes(report.raw_text_key).decode("utf-8"))
        pages = [re.sub(r"\s+", "", str(page.get("text") or "")) for page in raw.get("pages", [])]
    except Exception:  # noqa: BLE001 - 排序是展示增强，读不到就回退
        return {}
    if not pages:
        return {}

    positions: dict[str, tuple[int, int]] = {}
    for metric in revision.metrics:
        spec = rules.DEFAULT_SPEC_BY_CODE.get(metric.metric_code, {})
        needles = [
            metric.name_cn,
            spec.get("name_cn"),
            *(spec.get("aliases") or []),
            metric.metric_code,
        ]
        normalized_needles = [
            re.sub(r"\s+", "", str(needle))
            for needle in needles
            if needle and str(needle).strip()
        ]
        # 优先在指标声明的页码里找「项目名」；表格里的项目名比 LLM 引文更接近 PDF 顺序
        page_order = []
        if metric.page_no and 1 <= metric.page_no <= len(pages):
            page_order.append(metric.page_no)
        page_order.extend(index for index in range(1, len(pages) + 1) if index not in page_order)
        found: tuple[int, int] | None = None
        for page_index in page_order:
            page_text = pages[page_index - 1]
            for needle in normalized_needles:
                pos = page_text.find(needle)
                if pos >= 0:
                    found = (page_index, pos)
                    break
            if found is not None:
                break
        if found is None:
            # 名称找不到时退回引文位置（至少比纯字母序接近原文）
            needle = re.sub(r"\s+", "", metric.source_quote or "")
            if needle and len(needle) <= 300:
                for page_index, page_text in enumerate(pages, start=1):
                    pos = page_text.find(needle)
                    if pos >= 0:
                        found = (page_index, pos)
                        break
        if found is not None:
            positions[metric.id] = found
    return positions

def _revision_detail(revision: ExamRevision, report: ExamReport,
                     customer: Customer | None) -> dict[str, Any]:
    confirmed = revision.status in (REV_CONFIRMED, REV_EFFECTIVE)
    basic_found = 0
    if customer is not None:
        basic_found += 1 if customer.name and not customer.name.startswith("待确认客户") else 0
        basic_found += 1 if customer.gender != "unknown" else 0
        basic_found += 1 if customer.birth_date is not None else 0
    basic_found += 1 if report.report_date is not None else 0
    positions = _metric_source_positions(report, revision)
    ordered_metrics = sorted(
        revision.metrics,
        key=lambda metric: (
            positions.get(metric.id, (metric.page_no or 10**6, 10**6)),
            metric.metric_code,
        ),
    )
    return {
        **_revision_info(revision, report.effective_revision_id),
        "basic": {
            "name": customer.name if customer is not None else None,
            "gender": customer.gender if customer is not None else "unknown",
            "birth_date": customer.birth_date if customer is not None else None,
            "report_date": report.report_date,
            "phone_masked": customer.phone_masked if customer is not None else None,
            # 人工确认过的基础信息按 1.0 计；draft 阶段按识别到的字段比例给分
            "confidence": 1.0 if confirmed else round(basic_found / 4, 2),
        },
        "metrics": [
            {
                "metric_code": metric.metric_code,
                "name_cn": metric.name_cn,
                "value_num": metric.value_num,
                "unit": metric.unit,
                "ref_low": metric.ref_low,
                "ref_high": metric.ref_high,
                "judgment": metric.judgment,
                "review_status": metric.review_status,
                "confidence": metric.confidence,
                "source_quote": metric.source_quote,
                "page_no": metric.page_no,
                "row_version": metric.row_version,
                "reviewed_by": metric.reviewed_by,
            }
            for metric in ordered_metrics
        ],
        "doctor_notes": [
            {"text": note.text, "page_no": note.page_no, "confirmed": note.confirmed}
            for note in revision.doctor_notes
        ],
    }

def _job_progress(job: Job) -> dict[str, Any]:
    stages = _stage_list(job)
    done = sum(1 for stage in stages if stage.status in JOB_DONE_STATUSES)
    return {
        "id": job.id,
        "kind": job.kind,
        "status": job.status,
        "error_code": job.error_code,
        "progress": round(done / len(stages), 4) if stages else 0.0,
        "stages": [
            {
                "name": stage.name,
                "seq": stage.seq,
                "status": stage.status,
                "attempts": stage.attempts,
                "error_code": stage.error_code,
                "checkpoint": stage.checkpoint_json or {},
            }
            for stage in stages
        ],
    }

def _stage_list(job: Job) -> list[JobStage]:
    """job.stages 关系已按 seq 排序；单独抽出来便于测试替换。"""
    return list(job.stages)

def _build_snapshot(db: Session, report: ExamReport, revision: ExamRevision) -> dict[str, Any]:
    customer = db.get(Customer, report.customer_id)
    specs = load_spec_map(db)
    by_code = {metric.metric_code: metric for metric in revision.metrics}
    metric_rows: list[dict[str, Any]] = []
    for code, spec in specs.items():
        metric = by_code.get(code)
        if metric is None:
            # 字典里有但本次报告没抽到：显式记 missing，而不是让下游以为「正常」
            metric_rows.append({
                "metric_code": code,
                "name_cn": spec.get("name_cn", ""),
                "value_num": None,
                "unit": spec.get("unit", ""),
                "ref_low": spec.get("ref_low"),
                "ref_high": spec.get("ref_high"),
                "judgment": "missing",
                "review_status": "missing",
                "confidence": 0.0,
            })
            continue
        metric_rows.append({
            "metric_code": metric.metric_code,
            "name_cn": metric.name_cn,
            "value_num": metric.value_num,
            "unit": metric.unit,
            "ref_low": metric.ref_low,
            "ref_high": metric.ref_high,
            "judgment": metric.judgment,
            "review_status": metric.review_status,
            "confidence": metric.confidence,
        })
    confirmed_at = revision.confirmed_at or utcnow()
    return {
        # 版本号：rev_no 是业务版本，revision_id 是技术主键，两个都存，排查时不用 join
        "revision_id": revision.id,
        "rev_no": revision.rev_no,
        "status": REV_EFFECTIVE,
        "extractor_version": revision.extractor_version,
        "confirmed_by": revision.confirmed_by,
        "confirmed_at": confirmed_at.isoformat(),
        "basic": {
            "name": customer.name if customer is not None else "",
            "gender": customer.gender if customer is not None else "unknown",
            "birth_date": _iso(customer.birth_date) if customer is not None else None,
            "report_date": _iso(report.report_date),
            "phone_masked": customer.phone_masked if customer is not None else None,
        },
        "metrics": metric_rows,
        "doctor_notes": [
            {"text": note.text, "page_no": note.page_no, "confirmed": note.confirmed}
            for note in revision.doctor_notes
        ],
    }
