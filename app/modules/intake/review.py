"""intake 人工门禁：基础信息、指标核对、确认生效。"""

from __future__ import annotations

import logging
from typing import Any

from sqlalchemy import update
from sqlalchemy.orm import Session

from app.core.audit import log_audit
from app.core.errors import AppError, ErrorCode
from app.models.base import utcnow
from app.models.domain import Customer
from app.models.intake import (
    REPORT_EFFECTIVE,
    REPORT_FAILED,
    REPORT_REVIEWING,
    REV_CONFIRMED,
    REV_DRAFT,
    REV_EFFECTIVE,
    REV_SUPERSEDED,
    ExamReport,
    ExamRevision,
)
from app.modules.intake import rules
from app.modules.intake.extractor import load_spec_map
from app.modules.intake.pipeline import MIN_METRICS

from .common import (
    _build_snapshot,
    _coerce_date,
    _ensure_no_active_parse,
    _get_report,
    _iso,
    _latest_revision,
)
from .constants import ALLOWED_BASIC_PATCH, GENDER_VALUES

logger = logging.getLogger("zhixing.intake")

def confirm_basic(db: Session, report_id: str, *, org_id: str, actor_id: str,
                  patch: dict[str, Any] | None) -> ExamRevision:
    """门禁1。只允许「解析成功且指标足够」的 draft 修订进入；确认后修订变 confirmed，报告进入 reviewing。

    两道额外防守（审查发现的漏洞）：
    1. 解析失败的 report 不能被确认——否则 failed 报告会被人工"点"成有效档案；
    2. 指标数少于 MIN_METRICS 的修订不能确认——那是 pipeline 判失败转人工的形态，
       人工应该在「新建报告/补录」流程里处理，而不是硬推门禁。
    """
    report = _get_report(db, report_id, org_id=org_id)
    _ensure_no_active_parse(db, report)
    if report.status == REPORT_FAILED:
        raise AppError(
            ErrorCode.INVALID_STATE,
            "该报告解析失败（可能是扫描件或版式损坏），不能确认基础信息；请重新上传或走人工补录",
        )
    revision = _latest_revision(db, report)
    if revision is None:
        raise AppError(ErrorCode.INVALID_STATE, "报告还没有解析结果，无法确认基础信息")
    if len(revision.metrics) < MIN_METRICS:
        raise AppError(
            ErrorCode.INVALID_STATE,
            f"仅抽取到 {len(revision.metrics)} 项指标（少于 {MIN_METRICS} 项），该报告已按失败转人工，不能确认",
        )
    if revision.status != REV_DRAFT:
        raise AppError(
            ErrorCode.INVALID_STATE,
            f"修订 r{revision.rev_no} 当前状态为 {revision.status}，只有 draft 修订可以确认基础信息",
        )
    patch = dict(patch or {})
    unknown = sorted(set(patch) - ALLOWED_BASIC_PATCH)
    if unknown:
        raise AppError(ErrorCode.VALIDATION_FAILED, f"不支持修改的字段: {unknown}")

    before, after = _apply_basic_patch(db, report, patch)
    now = utcnow()
    # 条件更新（CAS）：两个窗口同时点「确认」时只有一个能成功，避免出现两次确认、两份不同的 confirmed 记录
    updated = db.execute(
        update(ExamRevision)
        .where(ExamRevision.id == revision.id, ExamRevision.status == REV_DRAFT)
        .values(status=REV_CONFIRMED, confirmed_by=actor_id, confirmed_at=now)
    ).rowcount
    if not updated:
        db.rollback()
        raise AppError(ErrorCode.INVALID_STATE, "该修订已被他人确认，请刷新后重试")
    report.status = REPORT_REVIEWING
    log_audit(
        db,
        org_id=report.org_id,
        actor_id=actor_id,
        action="intake.confirm_basic",
        object_type="exam_revision",
        object_id=revision.id,
        before={"revision_status": REV_DRAFT, **before},
        after={"revision_status": REV_CONFIRMED, **after},
    )
    db.commit()
    db.refresh(revision)
    return revision

def _apply_basic_patch(db: Session, report: ExamReport, patch: dict[str, Any]) -> tuple[dict, dict]:
    customer = db.get(Customer, report.customer_id)
    if customer is None:  # pragma: no cover - 外键保证存在
        raise AppError(ErrorCode.NOT_FOUND, "客户档案不存在", 404)
    before = {
        "basic": {"name": customer.name, "gender": customer.gender,
                  "birth_date": _iso(customer.birth_date), "phone_masked": customer.phone_masked},
        "report_date": _iso(report.report_date),
    }
    if "name" in patch:
        name = str(patch["name"] or "").strip()
        if not name or len(name) > 60:
            raise AppError(ErrorCode.VALIDATION_FAILED, "姓名不能为空且不能超过 60 字")
        customer.name = name
    if "gender" in patch:
        gender = str(patch["gender"])
        if gender not in GENDER_VALUES:
            raise AppError(ErrorCode.VALIDATION_FAILED, "性别只能是 male/female/unknown")
        customer.gender = gender
    if "birth_date" in patch:
        customer.birth_date = _coerce_date(patch["birth_date"])
    if "phone_masked" in patch:
        customer.phone_masked = str(patch["phone_masked"])[:30]
    if "report_date" in patch:
        report.report_date = _coerce_date(patch["report_date"])
    after = {
        "basic": {"name": customer.name, "gender": customer.gender,
                  "birth_date": _iso(customer.birth_date), "phone_masked": customer.phone_masked},
        "report_date": _iso(report.report_date),
    }
    return before, after

def review_metrics(db: Session, report_id: str, *, org_id: str, actor_id: str,
                   items: list[dict[str, Any]]) -> ExamRevision:
    """门禁2。逐项 adopted/corrected；人工改过的值以人工为准并重算 judgment。

    乐观锁：客户端带回 row_version，与库里不一致直接 409——宁可让前端刷新，
    也不能让两个人静默覆盖对方的修改（医疗数据上这是事故级问题）。
    """
    report = _get_report(db, report_id, org_id=org_id)
    _ensure_no_active_parse(db, report)
    revision = _latest_revision(db, report)
    if revision is None:
        raise AppError(ErrorCode.INVALID_STATE, "报告还没有解析结果，无法核对指标")
    if revision.status != REV_CONFIRMED:
        raise AppError(
            ErrorCode.INVALID_STATE,
            "请先完成「确认基础信息」门禁，再核对指标",
        )
    if not items:
        raise AppError(ErrorCode.VALIDATION_FAILED, "items 不能为空")

    specs = load_spec_map(db)
    metrics = {metric.metric_code: metric for metric in revision.metrics}
    for item in items:
        code = str(item.get("metric_code") or "")
        action = str(item.get("action") or "")
        metric = metrics.get(code)
        if metric is None:
            raise AppError(ErrorCode.VALIDATION_FAILED, f"指标 {code} 不在当前修订里")
        submitted = item.get("row_version")
        if submitted is not None and int(submitted) != metric.row_version:
            raise AppError(
                ErrorCode.CONFLICT,
                f"指标 {code} 已被他人修改（当前版本 {metric.row_version}，提交版本 {submitted}），请刷新后重试",
                409,
            )
        before = {"review_status": metric.review_status, "value_num": metric.value_num,
                  "judgment": metric.judgment, "row_version": metric.row_version}
        if action == "adopted":
            metric.review_status = "adopted"
        elif action == "corrected":
            value = item.get("value_num")
            if value is None:
                raise AppError(ErrorCode.VALIDATION_FAILED, f"修正指标 {code} 必须提供 value_num")
            spec = specs.get(code, {})
            ref_low = metric.ref_low if metric.ref_low is not None else spec.get("ref_low")
            ref_high = metric.ref_high if metric.ref_high is not None else spec.get("ref_high")
            metric.value_num = float(value)
            metric.ref_low = ref_low
            metric.ref_high = ref_high
            metric.judgment = rules.judge(float(value), ref_low, ref_high)
            metric.review_status = "corrected"
            # 刻意不改 metric.confidence：那是 AI 的原始置信度，留作质量追溯；
            # 人工修正后「以人工为准」，confidence 不参与任何决策。
        else:
            raise AppError(ErrorCode.VALIDATION_FAILED, f"不支持的 action: {action}")

        metric.reviewed_by = actor_id
        metric.row_version += 1
        log_audit(
            db,
            org_id=report.org_id,
            actor_id=actor_id,
            action=f"intake.metric_{action}",
            object_type="metric_value",
            object_id=metric.id,
            before=before,
            after={"review_status": metric.review_status, "value_num": metric.value_num,
                   "judgment": metric.judgment, "row_version": metric.row_version},
        )

    report.status = REPORT_REVIEWING
    db.commit()
    return revision

def confirm_effective(db: Session, report_id: str, *, org_id: str, actor_id: str) -> ExamRevision:
    """门禁3。全部指标核对完才能生效；旧生效修订置 superseded，并冻结 snapshot_json。

    为什么冻结快照：下游干预方案、审计回放、甚至纠纷复盘都需要知道「当时看到的是哪一版」，
    不能因为后续改指标就悄悄改变已签发内容的含义。
    """
    report = _get_report(db, report_id, org_id=org_id)
    _ensure_no_active_parse(db, report)
    if report.status == REPORT_FAILED:
        raise AppError(
            ErrorCode.INVALID_STATE,
            "该报告解析失败，不能确认生效；请重新上传或走人工补录",
        )
    revision = _latest_revision(db, report)
    if revision is None:
        raise AppError(ErrorCode.INVALID_STATE, "报告还没有解析结果，无法确认生效")
    if len(revision.metrics) < MIN_METRICS:
        raise AppError(
            ErrorCode.INVALID_STATE,
            f"仅抽取到 {len(revision.metrics)} 项指标（少于 {MIN_METRICS} 项），不能确认生效",
        )
    if revision.status != REV_CONFIRMED:
        raise AppError(
            ErrorCode.INVALID_STATE,
            f"修订 r{revision.rev_no} 当前状态为 {revision.status}，请先完成基础信息确认与指标核对",
        )
    pending = [metric.metric_code for metric in revision.metrics if metric.review_status == "pending"]
    if pending:
        raise AppError(
            ErrorCode.INVALID_STATE,
            f"还有 {len(pending)} 项指标未核对（如 {', '.join(pending[:5])}），不能确认生效",
        )

    old_revision_id = report.effective_revision_id
    old_revision = db.get(ExamRevision, old_revision_id) if old_revision_id else None
    snapshot = _build_snapshot(db, report, revision)
    # CAS：两个窗口同时点「确认生效」时只有一个能成功，否则会切两次指针、写两条 audit
    updated = db.execute(
        update(ExamRevision)
        .where(ExamRevision.id == revision.id, ExamRevision.status == REV_CONFIRMED)
        .values(status=REV_EFFECTIVE, snapshot_json=snapshot)
    ).rowcount
    if not updated:
        db.rollback()
        raise AppError(ErrorCode.INVALID_STATE, "该修订已被他人确认生效，请刷新后重试")

    if old_revision is not None and old_revision.id != revision.id:
        old_revision.status = REV_SUPERSEDED

    report.effective_revision_id = revision.id
    report.status = REPORT_EFFECTIVE
    log_audit(
        db,
        org_id=report.org_id,
        actor_id=actor_id,
        action="intake.confirm_effective",
        object_type="exam_revision",
        object_id=revision.id,
        before={"effective_revision_id": old_revision_id,
                "old_revision_status": old_revision.status if old_revision else None},
        after={"effective_revision_id": revision.id, "revision_status": REV_EFFECTIVE,
               "rev_no": revision.rev_no, "snapshot_frozen": True},
    )
    db.commit()
    db.refresh(revision)
    return revision
