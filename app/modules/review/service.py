"""复评（T2）：同一客户多次体检的趋势与「上一次 vs 最新一次」对比。

趋势判定没有指标方向字段可用（metric_dict 只有 ref_low/ref_high），所以用
「到参考区间的距离」：区间内距离=0；区间外=超出量。距离变小=改善、变大=恶化、
相等=持平；无参考区间=unknown（不伪造改善/恶化结论）。
"""
from __future__ import annotations

import datetime as dt
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.errors import AppError, ErrorCode
from app.models.domain import Customer
from app.models.intake import REV_EFFECTIVE, ExamReport, ExamRevision, MetricValue

TREND_IMPROVED = "improved"
TREND_WORSENED = "worsened"
TREND_FLAT = "flat"
TREND_NEW = "new"
TREND_MISSING = "missing"
TREND_UNKNOWN = "unknown"


def _get_customer(db: Session, customer_id: str, *, org_id: str) -> Customer:
    customer = db.get(Customer, customer_id)
    if customer is None or customer.org_id != org_id:
        raise AppError(ErrorCode.NOT_FOUND, f"客户不存在: {customer_id}", 404)
    return customer


def _effective_revisions(db: Session, customer: Customer) -> list[tuple[ExamRevision, ExamReport]]:
    rows = db.execute(
        select(ExamRevision, ExamReport)
        .join(ExamReport, ExamReport.id == ExamRevision.report_id)
        .where(
            ExamReport.org_id == customer.org_id,
            ExamReport.customer_id == customer.id,
            ExamRevision.status == REV_EFFECTIVE,
        )
    ).all()
    # report_date 可能为空：空日期排在最后，再按创建时间稳定排序（SQLite 的 NULLS LAST 不通用）
    rows.sort(
        key=lambda pair: (
            pair[1].report_date or dt.date.max,
            pair[1].created_at or dt.datetime.min,
        )
    )
    return [(revision, report) for revision, report in rows]


def _side(value: float | None, ref_low: float | None, ref_high: float | None) -> str:
    """数值在参考区间的哪一侧：low / high / normal / unknown。"""
    if value is None or ref_low is None or ref_high is None:
        return "unknown"
    if value < ref_low:
        return "low"
    if value > ref_high:
        return "high"
    return "normal"


def _distance_to_range(value: float | None, ref_low: float | None, ref_high: float | None) -> float | None:
    """数值到参考区间的距离：区间内 0，区间外为超出量；参考区间不全时返回 None。"""
    if value is None or ref_low is None or ref_high is None:
        return None
    if value < ref_low:
        return ref_low - value
    if value > ref_high:
        return value - ref_high
    return 0.0


def _point(metric: MetricValue, revision: ExamRevision, report: ExamReport) -> dict[str, Any]:
    return {
        "revision_id": revision.id,
        "report_id": report.id,
        "report_date": report.report_date.isoformat() if report.report_date else None,
        "value_num": metric.value_num,
        "unit": metric.unit,
        "judgment": metric.judgment,
        "ref_low": metric.ref_low,
        "ref_high": metric.ref_high,
    }


def metric_trend(
    db: Session,
    customer_id: str,
    *,
    org_id: str,
    codes: list[str] | None = None,
    limit: int = 12,
) -> dict[str, Any]:
    customer = _get_customer(db, customer_id, org_id=org_id)
    revisions = _effective_revisions(db, customer)[-limit:]

    series: dict[str, list[dict[str, Any]]] = {}
    names: dict[str, str] = {}
    for revision, report in revisions:
        by_code = {metric.metric_code: metric for metric in revision.metrics}
        wanted = codes if codes else sorted(by_code)
        for code in wanted:
            metric = by_code.get(code)
            if metric is None:
                continue
            names.setdefault(code, metric.name_cn)
            series.setdefault(code, []).append(_point(metric, revision, report))

    return {
        "customer_id": customer.id,
        "customer_name": customer.name,
        "series": series,
        "metrics": {code: {"name_cn": names.get(code, code)} for code in series},
        "revisions": [
            {
                "revision_id": revision.id,
                "report_id": report.id,
                "report_date": report.report_date.isoformat() if report.report_date else None,
            }
            for revision, report in revisions
        ],
    }


def review_diff(db: Session, customer_id: str, *, org_id: str) -> dict[str, Any]:
    customer = _get_customer(db, customer_id, org_id=org_id)
    revisions = _effective_revisions(db, customer)
    if len(revisions) < 2:
        return {
            "available": False,
            "customer_id": customer.id,
            "reason": "该客户还没有两份已生效报告（至少需要两次已生效体检才能复评）",
            "items": [],
        }

    (before_revision, before_report), (after_revision, after_report) = revisions[-2], revisions[-1]
    before = {metric.metric_code: metric for metric in before_revision.metrics}
    after = {metric.metric_code: metric for metric in after_revision.metrics}

    items: list[dict[str, Any]] = []
    for code in sorted(set(before) | set(after)):
        old_metric, new_metric = before.get(code), after.get(code)
        sample = new_metric or old_metric
        assert sample is not None
        before_value = old_metric.value_num if old_metric else None
        after_value = new_metric.value_num if new_metric else None
        delta = (
            round(after_value - before_value, 6)
            if before_value is not None and after_value is not None
            else None
        )

        if old_metric is None:
            trend = TREND_NEW
            reason = "本次新出现的指标"
        elif new_metric is None:
            trend = TREND_MISSING
            reason = "上次有、本次缺失的指标"
        else:
            units = {unit for unit in (old_metric.unit, new_metric.unit) if unit}
            if len(units) > 1:
                trend = TREND_UNKNOWN
                reason = "单位不一致，无法直接比较"
                delta = None  # 单位不可比时连差值都不该给，避免误导
            else:
                distance_before = _distance_to_range(before_value, old_metric.ref_low, old_metric.ref_high)
                distance_after = _distance_to_range(after_value, new_metric.ref_low, new_metric.ref_high)
                if distance_before is None or distance_after is None:
                    trend = TREND_UNKNOWN
                    reason = "缺少参考区间，无法判断方向"
                elif _side(before_value, old_metric.ref_low, old_metric.ref_high) == "low" and \
                        _side(after_value, new_metric.ref_low, new_metric.ref_high) == "high":
                    trend = TREND_UNKNOWN
                    reason = "从偏低跨到偏高，方向不明确"
                elif _side(before_value, old_metric.ref_low, old_metric.ref_high) == "high" and \
                        _side(after_value, new_metric.ref_low, new_metric.ref_high) == "low":
                    trend = TREND_UNKNOWN
                    reason = "从偏高跨到偏低，方向不明确"
                else:
                    moved = round(distance_after - distance_before, 9)
                    if moved < -1e-9:
                        trend = TREND_IMPROVED
                        reason = "离参考区间更近"
                    elif moved > 1e-9:
                        trend = TREND_WORSENED
                        reason = "离参考区间更远"
                    else:
                        trend = TREND_FLAT
                        reason = "与参考区间距离不变"

        items.append({
            "metric_code": code,
            "name_cn": (new_metric or old_metric).name_cn if (new_metric or old_metric) else code,
            "unit": (new_metric or old_metric).unit,
            "before": before_value,
            "after": after_value,
            "delta": delta,
            "before_judgment": old_metric.judgment if old_metric else None,
            "after_judgment": new_metric.judgment if new_metric else None,
            "ref_low": (new_metric or old_metric).ref_low,
            "ref_high": (new_metric or old_metric).ref_high,
            "trend": trend,
            "reason": reason,
        })

    return {
        "available": True,
        "customer_id": customer.id,
        "customer_name": customer.name,
        "rule": "distance_to_ref_range",
        "base": {
            "revision_id": before_revision.id,
            "report_id": before_report.id,
            "report_date": before_report.report_date.isoformat() if before_report.report_date else None,
        },
        "latest": {
            "revision_id": after_revision.id,
            "report_id": after_report.id,
            "report_date": after_report.report_date.isoformat() if after_report.report_date else None,
        },
        "items": items,
    }
