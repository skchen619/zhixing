"""plan 模块路由：生成草稿 / 详情 / 签发（门禁 4）/ 退回。

签发的 actor 取自演示身份（X-User-Email 可切），不是客户端自报的字段——
审计里的 approved_by 必须来自服务端身份解析，否则「谁签的」不可信。
"""
from __future__ import annotations

import datetime as dt

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.api.deps import get_db, get_demo_user, get_org_id, require_role
from app.core.rate_limit import enforce_rate_limit
from app.core.roles import ROLE_ADMIN, ROLE_CONSULTANT, ROLE_REVIEWER
from app.models.domain import User
from app.modules.plan import checkin, generator, policy, service

router = APIRouter()


class GenerateIn(BaseModel):
    revision_id: str = Field(..., min_length=1)
    start_date: dt.date | None = None


class ApproveIn(BaseModel):
    note: str = ""


class RejectIn(BaseModel):
    reason: str = Field(..., min_length=1, max_length=500)


@router.get("", summary="方案列表（SPA 表格用，按创建时间倒序）")
def list_plans(
    limit: int = Query(200, ge=1, le=500),
    db: Session = Depends(get_db),
    org_id: str = Depends(get_org_id),
) -> dict:
    items = service.list_plans(db, org_id=org_id, limit=limit)
    return {"items": items, "total": len(items)}


@router.post("/generate", status_code=201, summary="按生效修订生成方案草稿（无依据则拒答）")
def generate(
    payload: GenerateIn,
    db: Session = Depends(get_db),
    user: User = Depends(require_role(ROLE_CONSULTANT, ROLE_ADMIN)),
) -> dict:
    plan = generator.generate_plan(
        db,
        org_id=user.org_id,
        revision_id=payload.revision_id,
        start_date=payload.start_date,
    )
    return service.get_plan(db, plan.id, org_id=user.org_id)


@router.get("/answerability", summary="回答准入：政策闸门 + 证据闸门（问答/Agent 复用同一判定）")
def answerability(
    query: str,
    guideline_id: list[str] | None = None,
    db: Session = Depends(get_db),
    user: User = Depends(get_demo_user),
) -> dict:
    return policy.answerability(
        db, org_id=user.org_id, query=query, guideline_ids=guideline_id
    ).as_dict()


@router.get("/{plan_id}", summary="方案详情：claims 引用状态 + 28 天任务")
def get_plan(plan_id: str, db: Session = Depends(get_db),
             user: User = Depends(get_demo_user)) -> dict:
    return service.get_plan(db, plan_id, org_id=user.org_id)


@router.post("/{plan_id}/approve", summary="门禁 4：人工签发并冻结快照")
def approve(
    plan_id: str,
    payload: ApproveIn | None = None,
    db: Session = Depends(get_db),
    user: User = Depends(require_role(ROLE_REVIEWER, ROLE_ADMIN)),
) -> dict:
    plan = service.approve_plan(
        db, plan_id, org_id=user.org_id, actor_id=user.id, note=(payload.note if payload else "")
    )
    return service.get_plan(db, plan.id, org_id=user.org_id)


class CheckinIn(BaseModel):
    checkin_date: dt.date
    status: str = Field(..., pattern="^(done|skipped)$")
    note: str | None = Field(default=None, max_length=200)


@router.get("/{plan_id}/checkins", summary="打卡记录 + 依从性汇总（完成/跳过/完成率）")
def list_checkins(
    plan_id: str,
    db: Session = Depends(get_db),
    user: User = Depends(get_demo_user),
) -> dict:
    return checkin.get_checkins(db, plan_id, org_id=user.org_id)


@router.post("/{plan_id}/tasks/{task_id}/checkins", summary="任务打卡（同任务同天幂等 upsert）")
def upsert_checkin(
    plan_id: str,
    task_id: str,
    payload: CheckinIn,
    db: Session = Depends(get_db),
    user: User = Depends(require_role(ROLE_CONSULTANT, ROLE_ADMIN)),
) -> dict:
    enforce_rate_limit(user, "checkin")
    return checkin.upsert_checkin(
        db, plan_id, task_id,
        org_id=user.org_id, actor_id=user.id,
        checkin_date=payload.checkin_date, status=payload.status, note=payload.note,
    )


@router.post("/{plan_id}/reject", summary="退回：记录原因并作废当前版本")
def reject(
    payload: RejectIn,
    plan_id: str,
    db: Session = Depends(get_db),
    user: User = Depends(require_role(ROLE_REVIEWER, ROLE_ADMIN)),
) -> dict:
    plan = service.reject_plan(db, plan_id, org_id=user.org_id, actor_id=user.id,
                               reason=payload.reason)
    return service.get_plan(db, plan.id, org_id=user.org_id)

