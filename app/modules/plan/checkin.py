"""打卡服务（T1）：28 天任务的执行记录。

规则：
- 只允许给「本机构 + 已签发」方案打卡；
- 同 (plan, task, date) 幂等 upsert：重复提交更新状态而不是新增行；
- 打卡日期不能晚于今天（客户当地日期由前端传，先不做时区换算）；
- 每次打卡写审计 `plan.checkin`（谁把哪个任务改成什么）。
"""
from __future__ import annotations

import datetime as dt
from typing import Any

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.audit import log_audit
from app.core.errors import AppError, ErrorCode
from app.models.plan import (
    PLAN_APPROVED,
    PLAN_CHECKIN_DONE,
    PLAN_CHECKIN_SKIPPED,
    PLAN_DAYS,
    Plan,
    PlanCheckin,
    PlanTask,
)

CHECKIN_STATUSES = (PLAN_CHECKIN_DONE, PLAN_CHECKIN_SKIPPED)


def _get_plan(db: Session, plan_id: str, *, org_id: str) -> Plan:
    plan = db.get(Plan, plan_id)
    if plan is None or plan.org_id != org_id:
        raise AppError(ErrorCode.NOT_FOUND, f"方案不存在: {plan_id}", 404)
    return plan


def _get_task(db: Session, plan: Plan, task_id: str) -> PlanTask:
    task = db.get(PlanTask, task_id)
    if task is None or task.plan_id != plan.id:
        raise AppError(ErrorCode.NOT_FOUND, f"任务不存在或不属于该方案: {task_id}", 404)
    return task


def _serialize(row: PlanCheckin) -> dict[str, Any]:
    return {
        "id": row.id,
        "plan_id": row.plan_id,
        "task_id": row.task_id,
        "checkin_date": row.checkin_date.isoformat(),
        "status": row.status,
        "note": row.note,
        "actor_id": row.actor_id,
        "created_at": row.created_at.isoformat() if row.created_at else None,
        "updated_at": row.updated_at.isoformat() if row.updated_at else None,
    }


def upsert_checkin(
    db: Session,
    plan_id: str,
    task_id: str,
    *,
    org_id: str,
    actor_id: str,
    checkin_date: dt.date,
    status: str,
    note: str | None = None,
) -> dict[str, Any]:
    plan = _get_plan(db, plan_id, org_id=org_id)
    task = _get_task(db, plan, task_id)

    if plan.status != PLAN_APPROVED:
        raise AppError(
            ErrorCode.INVALID_STATE,
            f"只有已签发的方案可以打卡（当前状态 {plan.status}）",
            409,
        )
    if status not in CHECKIN_STATUSES:
        raise AppError(ErrorCode.VALIDATION_FAILED, f"打卡状态只能是 {CHECKIN_STATUSES}", 422)
    today = dt.date.today()
    if checkin_date > today:
        raise AppError(ErrorCode.VALIDATION_FAILED, "打卡日期不能晚于今天", 422)
    earliest = plan.start_date or (today - dt.timedelta(days=90))
    if checkin_date < earliest:
        raise AppError(ErrorCode.VALIDATION_FAILED, f"打卡日期不能早于计划开始日期 {earliest}", 422)
    # 计划是 28 天窗口：逾期后不能再往窗口外打卡，否则完成率会超过 100%
    if plan.start_date is not None:
        window_end = plan.start_date + dt.timedelta(days=PLAN_DAYS - 1)
        if checkin_date > window_end:
            raise AppError(
                ErrorCode.VALIDATION_FAILED,
                f"打卡日期超出计划窗口（最后一天 {window_end}），请调整计划或走复评",
                422,
            )
    if note is not None and len(note) > 200:
        raise AppError(ErrorCode.VALIDATION_FAILED, "备注不能超过 200 字", 422)

    row = db.scalar(
        select(PlanCheckin).where(
            PlanCheckin.plan_id == plan.id,
            PlanCheckin.task_id == task.id,
            PlanCheckin.checkin_date == checkin_date,
        )
    )
    before = _serialize(row) if row is not None else None
    if row is None:
        row = PlanCheckin(
            org_id=org_id,
            plan_id=plan.id,
            task_id=task.id,
            checkin_date=checkin_date,
            status=status,
            note=note,
            actor_id=actor_id,
        )
        db.add(row)
        try:
            db.flush()
        except IntegrityError:
            # 并发打卡同任务同天：唯一约束先命中（另一个请求已插入），回滚后按「更新」处理
            db.rollback()
            row = db.scalar(
                select(PlanCheckin).where(
                    PlanCheckin.plan_id == plan_id,
                    PlanCheckin.task_id == task_id,
                    PlanCheckin.checkin_date == checkin_date,
                )
            )
            if row is None:
                raise AppError(ErrorCode.INVALID_STATE, "打卡并发冲突，请重试", 409)
            row.status = status
            row.note = note
            row.actor_id = actor_id
            db.flush()
    else:
        row.status = status
        row.note = note
        row.actor_id = actor_id
        row.org_id = org_id
    db.flush()
    log_audit(
        db,
        org_id=org_id,
        actor_id=actor_id,
        action="plan.checkin",
        object_type="plan",
        object_id=plan.id,
        before=before,
        after=_serialize(row),
    )
    db.commit()
    db.refresh(row)
    return _serialize(row)


def get_checkins(db: Session, plan_id: str, *, org_id: str) -> dict[str, Any]:
    plan = _get_plan(db, plan_id, org_id=org_id)
    rows = db.scalars(
        select(PlanCheckin)
        .where(PlanCheckin.plan_id == plan.id)
        .order_by(PlanCheckin.checkin_date, PlanCheckin.created_at)
    ).all()
    tasks = db.scalars(select(PlanTask).where(PlanTask.plan_id == plan.id)).all()

    # 完成率按「不同的打卡日期」算，不是按打卡行数：28 个任务同一天点完仍然只算 1 天
    done_dates = {row.checkin_date for row in rows if row.status == PLAN_CHECKIN_DONE}
    skipped_dates = {row.checkin_date for row in rows if row.status == PLAN_CHECKIN_SKIPPED}
    done = len(done_dates)
    skipped = len(skipped_dates)
    by_task: dict[str, dict[str, int]] = {
        task.id: {"done_days": 0, "skipped_days": 0} for task in tasks
    }
    for row in rows:
        bucket = by_task.setdefault(row.task_id, {"done_days": 0, "skipped_days": 0})
        if row.status == PLAN_CHECKIN_DONE:
            bucket["done_days"] += 1
        elif row.status == PLAN_CHECKIN_SKIPPED:
            bucket["skipped_days"] += 1

    return {
        "items": [_serialize(row) for row in rows],
        "summary": {
            "planned_days": PLAN_DAYS,
            "done_days": done,
            "skipped_days": skipped,
            "completion_rate": done / PLAN_DAYS,
            "by_task": [
                {"task_id": task_id, **counts} for task_id, counts in by_task.items()
            ],
        },
    }
