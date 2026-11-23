"""工作台总览：一次请求给 Vue 首屏所有聚合数字。

为什么单独一个模块/接口：SPA 的首屏（四张卡 + 最近报告）如果用前端打 4-5 个接口再拼，
首屏会出现「卡片数字先后跳变」；用一个只读聚合接口既快又稳，也方便以后加缓存。
"""
from __future__ import annotations

import datetime as dt

from fastapi import APIRouter, Depends
from sqlalchemy import case, func, select
from sqlalchemy.orm import Session

from app.api.deps import get_db, get_org_id
from app.models.base import utcnow
from app.models.intake import (
    REPORT_EFFECTIVE,
    REPORT_EXTRACTED,
    REPORT_FAILED,
    REPORT_PARSING,
    REPORT_REVIEWING,
    REPORT_UPLOADED,
    ExamReport,
)
from app.models.ops import AiTrace
from app.models.plan import CLAIM_VERIFIED, PLAN_APPROVED, PLAN_DRAFT, Claim, Plan
from app.modules.intake import service as intake_service

router = APIRouter()

# 这些状态属于「还没进人工门禁、需要人处理」的待办
_PENDING_REPORT_STATUSES = (REPORT_UPLOADED, REPORT_PARSING, REPORT_EXTRACTED, REPORT_REVIEWING)


def overview(db: Session, *, org_id: str) -> dict:
    """工作台数字：报告/方案状态分布、引用可溯源率、近 7 天模型成本、最近报告。"""
    report_counts = dict(
        db.execute(
            select(ExamReport.status, func.count())
            .where(ExamReport.org_id == org_id)
            .group_by(ExamReport.status)
        ).all()
    )
    plan_counts = dict(
        db.execute(
            select(Plan.status, func.count())
            .where(Plan.org_id == org_id)
            .group_by(Plan.status)
        ).all()
    )
    # 注意顺序：select 的第一列是 count(*)=总数，第二列才是 verified 的 sum。
    # 之前写反过（verified/total 互换），会让工作台显示「已核验 3 / 共 2 条」这种 150% 的荒谬数字。
    total, verified = db.execute(
        select(
            func.count(),
            func.coalesce(
                func.sum(case((Claim.status == CLAIM_VERIFIED, 1), else_=0)), 0
            ),
        )
        .select_from(Claim)
        .join(Plan, Plan.id == Claim.plan_id)
        .where(Plan.org_id == org_id)
    ).one()
    since = utcnow() - dt.timedelta(days=7)
    cost_cny, calls = db.execute(
        select(
            func.coalesce(func.sum(AiTrace.cost_cny), 0.0),
            func.count(),
        ).where(AiTrace.org_id == org_id, AiTrace.created_at >= since)
    ).one()

    return {
        "reports": {
            "total": sum(report_counts.values()),
            "pending": sum(report_counts.get(status, 0) for status in _PENDING_REPORT_STATUSES),
            "effective": int(report_counts.get(REPORT_EFFECTIVE, 0)),
            "failed": int(report_counts.get(REPORT_FAILED, 0)),
        },
        "plans": {
            "total": sum(plan_counts.values()),
            "draft": int(plan_counts.get(PLAN_DRAFT, 0)),
            "approved": int(plan_counts.get(PLAN_APPROVED, 0)),
        },
        "citation": {
            "verified": int(verified or 0),
            "total": int(total or 0),
            "ratio": round((verified or 0) / total, 4) if total else 0.0,
        },
        "cost": {"cny_7d": round(float(cost_cny or 0.0), 4), "calls_7d": int(calls or 0)},
        "recent_reports": intake_service.list_reports(db, org_id=org_id, limit=6),
    }


@router.get("/overview", summary="工作台总览（报告/方案/引用率/近 7 天成本）")
def get_overview(db: Session = Depends(get_db), org_id: str = Depends(get_org_id)) -> dict:
    return overview(db, org_id=org_id)


__all__ = ["router", "overview"]
