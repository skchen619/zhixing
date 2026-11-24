"""复评路由：指标趋势 + 两次生效修订对比（只读）。"""
from __future__ import annotations

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.api.deps import get_db, get_demo_user
from app.core.audit import log_audit
from app.core.rate_limit import enforce_rate_limit
from app.models.domain import User
from app.modules.review import service

router = APIRouter()


@router.get("/{customer_id}/metric-trend", summary="客户指标趋势（历次已生效修订）")
def metric_trend(
    customer_id: str,
    codes: str | None = Query(default=None, description="逗号分隔的指标码，如 fbg,ua"),
    limit: int = Query(default=12, ge=1, le=50),
    db: Session = Depends(get_db),
    user: User = Depends(get_demo_user),
) -> dict:
    enforce_rate_limit(user, "review")
    code_list = [code.strip() for code in codes.split(",") if code.strip()] if codes else None
    data = service.metric_trend(db, customer_id, org_id=user.org_id, codes=code_list, limit=limit)
    # 只记录实际命中的指标码：codes 是用户输入，原样落审计会被用来放大单行体积/伪造查询
    seen_codes = sorted((data.get("series") or {}).keys())
    log_audit(
        db,
        org_id=user.org_id,
        actor_id=user.id,
        action="review.view",
        object_type="customer",
        object_id=customer_id,
        after={"endpoint": "metric-trend", "codes": seen_codes, "limit": limit},
    )
    db.commit()
    return data


@router.get("/{customer_id}/review-diff", summary="复评对比：上一次 vs 最新一次已生效修订")
def review_diff(
    customer_id: str,
    db: Session = Depends(get_db),
    user: User = Depends(get_demo_user),
) -> dict:
    enforce_rate_limit(user, "review")
    data = service.review_diff(db, customer_id, org_id=user.org_id)
    log_audit(
        db,
        org_id=user.org_id,
        actor_id=user.id,
        action="review.view",
        object_type="customer",
        object_id=customer_id,
        after={"endpoint": "review-diff"},
    )
    db.commit()
    return data
