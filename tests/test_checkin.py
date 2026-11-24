"""打卡（T1）：幂等、机构边界、状态约束、依从性统计。"""
from __future__ import annotations

import datetime as dt

import pytest
from sqlalchemy import select

from app.core.errors import AppError
from app.models.base import utcnow
from app.models.domain import Customer, Org
from app.models.intake import ExamReport
from app.models.plan import PLAN_APPROVED, PLAN_DRAFT, Plan, PlanTask
from app.modules.plan import checkin as checkin_service

TODAY = dt.date.today()


def _plan_with_tasks(db, org_id: str, *, status: str = PLAN_APPROVED, count: int = 3):
    from test_plan import _make_revision

    revision, report = _make_revision(db, org_id)
    plan = Plan(
        org_id=org_id, customer_id=report.customer_id, revision_id=revision.id,
        status=status, summary="打卡测试方案",
    )
    db.add(plan)
    db.flush()
    tasks = []
    for index in range(count):
        task = PlanTask(
            plan_id=plan.id, week_no=1, day_no=index + 1,
            domain="diet", title=f"任务{index + 1}", status="pending",
        )
        db.add(task)
        tasks.append(task)
    db.commit()
    db.refresh(plan)
    return plan, tasks


def test_checkin_is_idempotent_per_task_and_date(db, org_id):
    plan, tasks = _plan_with_tasks(db, org_id)
    day = TODAY - dt.timedelta(days=1)

    first = checkin_service.upsert_checkin(
        db, plan.id, tasks[0].id, org_id=org_id, actor_id="usr_t",
        checkin_date=day, status="done", note="走了 8000 步",
    )
    db.commit()
    second = checkin_service.upsert_checkin(
        db, plan.id, tasks[0].id, org_id=org_id, actor_id="usr_t",
        checkin_date=day, status="skipped", note="临时加班",
    )
    db.commit()

    rows = db.scalars(select(checkin_service.PlanCheckin).where(
        checkin_service.PlanCheckin.plan_id == plan.id)).all()
    assert len(rows) == 1, "同任务同天重复打卡必须更新而不是新增"
    assert rows[0].status == "skipped"
    assert rows[0].note == "临时加班"
    assert second["id"] == first["id"]


def test_checkin_rejects_cross_org_plan(db, org_id):
    other = Org(id="org_checkin_other", name="别家机构", slug="checkin-other")
    db.add(other)
    db.flush()
    plan, tasks = _plan_with_tasks(db, org_id)
    plan.org_id = other.id
    db.commit()

    with pytest.raises(AppError) as excinfo:
        checkin_service.upsert_checkin(
            db, plan.id, tasks[0].id, org_id=org_id, actor_id="usr_t",
            checkin_date=TODAY, status="done",
        )
    assert excinfo.value.status_code == 404


def test_checkin_rejects_draft_plan(db, org_id):
    plan, tasks = _plan_with_tasks(db, org_id, status=PLAN_DRAFT)

    with pytest.raises(AppError) as excinfo:
        checkin_service.upsert_checkin(
            db, plan.id, tasks[0].id, org_id=org_id, actor_id="usr_t",
            checkin_date=TODAY, status="done",
        )
    assert excinfo.value.code == "INVALID_STATE"
    assert excinfo.value.status_code == 409


def test_checkin_rejects_future_date(db, org_id):
    plan, tasks = _plan_with_tasks(db, org_id)

    with pytest.raises(AppError) as excinfo:
        checkin_service.upsert_checkin(
            db, plan.id, tasks[0].id, org_id=org_id, actor_id="usr_t",
            checkin_date=TODAY + dt.timedelta(days=1), status="done",
        )
    assert excinfo.value.code == "VALIDATION_FAILED"
    assert excinfo.value.status_code == 422


def test_checkin_summary_counts_done_and_skipped(db, org_id):
    plan, tasks = _plan_with_tasks(db, org_id, count=3)
    day = TODAY - dt.timedelta(days=1)
    checkin_service.upsert_checkin(
        db, plan.id, tasks[0].id, org_id=org_id, actor_id="usr_t",
        checkin_date=day, status="done",
    )
    checkin_service.upsert_checkin(
        db, plan.id, tasks[1].id, org_id=org_id, actor_id="usr_t",
        checkin_date=day, status="skipped",
    )
    db.commit()

    result = checkin_service.get_checkins(db, plan.id, org_id=org_id)
    assert len(result["items"]) == 2
    assert result["summary"]["done_days"] == 1
    assert result["summary"]["skipped_days"] == 1
    assert result["summary"]["planned_days"] == 28
    assert result["summary"]["completion_rate"] == pytest.approx(1 / 28, rel=1e-6)


def test_checkin_writes_audit(db, org_id):
    from app.models.ops import AuditLog

    plan, tasks = _plan_with_tasks(db, org_id)
    checkin_service.upsert_checkin(
        db, plan.id, tasks[0].id, org_id=org_id, actor_id="usr_auditor",
        checkin_date=TODAY, status="done",
    )
    db.commit()

    audit = db.scalars(select(AuditLog).where(AuditLog.action == "plan.checkin")).all()
    assert audit, "打卡必须留审计"
    assert audit[-1].actor_id == "usr_auditor"
    assert audit[-1].object_id == plan.id


def test_checkin_api_returns_summary(client, db, org_id):
    plan, _tasks = _plan_with_tasks(db, org_id)

    response = client.get(f"/api/v1/plans/{plan.id}/checkins")

    assert response.status_code == 200
    body = response.json()
    assert body["summary"]["planned_days"] == 28
    assert body["items"] == []


def test_checkin_api_upsert(client, db, org_id):
    plan, tasks = _plan_with_tasks(db, org_id)

    response = client.post(
        f"/api/v1/plans/{plan.id}/tasks/{tasks[0].id}/checkins",
        json={"checkin_date": TODAY.isoformat(), "status": "done", "note": "今天完成"},
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["status"] == "done"
    assert body["task_id"] == tasks[0].id

def test_checkin_same_day_many_tasks_counts_one_day(db, org_id):
    """同一天把 28 个任务都点完，完成率仍然只有 1/28（按日期算，不按打卡行数）。"""
    from test_plan import _make_revision

    revision, report = _make_revision(db, org_id)
    plan = Plan(org_id=org_id, customer_id=report.customer_id, revision_id=revision.id,
                status=PLAN_APPROVED, summary="同日多任务")
    db.add(plan)
    db.flush()
    tasks = []
    for index in range(28):
        task = PlanTask(plan_id=plan.id, week_no=index // 7 + 1, day_no=index % 7 + 1,
                        domain="diet", title=f"任务{index}", status="pending")
        db.add(task)
        tasks.append(task)
    db.commit()

    day = TODAY - dt.timedelta(days=1)
    for task in tasks:
        checkin_service.upsert_checkin(
            db, plan.id, task.id, org_id=org_id, actor_id="usr_t",
            checkin_date=day, status="done",
        )
    db.commit()

    summary = checkin_service.get_checkins(db, plan.id, org_id=org_id)["summary"]
    assert summary["done_days"] == 1
    assert summary["completion_rate"] == pytest.approx(1 / 28)
def test_checkin_rejects_too_old_date(db, org_id):
    """打卡日期不能早于计划开始日期（防止随意补历史日期刷口径）。"""
    plan, tasks = _plan_with_tasks(db, org_id)
    plan.start_date = TODAY - dt.timedelta(days=10)
    db.commit()

    with pytest.raises(AppError) as excinfo:
        checkin_service.upsert_checkin(
            db, plan.id, tasks[0].id, org_id=org_id, actor_id="usr_t",
            checkin_date=TODAY - dt.timedelta(days=30), status="done",
        )
    assert excinfo.value.code == "VALIDATION_FAILED"
    assert excinfo.value.status_code == 422
def test_checkin_rejects_date_after_plan_window(db, org_id):
    """逾期后不能再往 28 天窗口外打卡（否则完成率会超过 100%）。"""
    plan, tasks = _plan_with_tasks(db, org_id)
    plan.start_date = TODAY - dt.timedelta(days=40)  # 窗口最后一天 = TODAY-13
    db.commit()

    with pytest.raises(AppError) as excinfo:
        checkin_service.upsert_checkin(
            db, plan.id, tasks[0].id, org_id=org_id, actor_id="usr_t",
            checkin_date=TODAY, status="done",
        )
    assert excinfo.value.code == "VALIDATION_FAILED"
    assert excinfo.value.status_code == 422