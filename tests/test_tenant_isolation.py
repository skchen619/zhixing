"""跨机构隔离回归：HTTP 层按 id 取对象一律 404，写操作不得有副作用（T2 起，T3/T4 追加）。"""
from __future__ import annotations

from factories import make_guideline, make_member, make_org, make_plan, make_report
from sqlalchemy import func, select

from app.models.domain import Customer
from app.models.intake import REPORT_EFFECTIVE, REV_DRAFT, REV_EFFECTIVE, ExamRevision
from app.models.ops import AuditLog
from app.models.plan import PLAN_DRAFT, Plan, PlanCheckin, PlanTask


def _outsider(db):
    org_b = make_org(db)
    return make_member(db, org_b)


def test_cross_org_report_detail_is_404(client, db, org_id):
    outsider = _outsider(db)
    report, _ = make_report(db, org_id)

    resp = client.get(f"/api/v1/intake/reports/{report.id}",
                      headers={"X-User-Email": outsider.email})

    assert resp.status_code == 404, resp.text
    assert resp.json()["detail"]["code"] == "NOT_FOUND"


def test_cross_org_confirm_basic_404_and_no_side_effect(client, db, org_id):
    outsider = _outsider(db)
    report, revision = make_report(db, org_id)
    audits_before = db.scalar(select(func.count()).select_from(AuditLog))

    resp = client.post(
        f"/api/v1/intake/reports/{report.id}/confirm-basic",
        json={"name": "越权改名", "gender": "male"},
        headers={"X-User-Email": outsider.email},
    )

    assert resp.status_code == 404, resp.text
    db.expire_all()
    assert db.get(ExamRevision, revision.id).status == REV_DRAFT
    assert db.scalar(select(func.count()).select_from(AuditLog)) == audits_before


def test_cross_org_metrics_404_and_no_side_effect(client, db, org_id):
    outsider = _outsider(db)
    report, revision = make_report(db, org_id)

    resp = client.put(
        f"/api/v1/intake/reports/{report.id}/metrics",
        json={"items": [{"metric_code": "M0", "action": "adopted"}]},
        headers={"X-User-Email": outsider.email},
    )

    assert resp.status_code == 404, resp.text
    db.expire_all()
    statuses = [metric.review_status for metric in db.get(ExamRevision, revision.id).metrics]
    assert statuses == ["pending"] * 5


def test_cross_org_confirm_effective_404(client, db, org_id):
    outsider = _outsider(db)
    report, _ = make_report(db, org_id)

    resp = client.post(f"/api/v1/intake/reports/{report.id}/confirm-effective",
                       headers={"X-User-Email": outsider.email})

    assert resp.status_code == 404, resp.text


def test_cross_org_reparse_404(client, db, org_id):
    outsider = _outsider(db)
    report, _ = make_report(db, org_id)

    resp = client.post(f"/api/v1/intake/reports/{report.id}/reparse",
                       headers={"X-User-Email": outsider.email})

    assert resp.status_code == 404, resp.text


def test_cross_org_original_404(client, db, org_id):
    """原件读取在 T2 之前就有 org 校验：作为回归保留。"""
    outsider = _outsider(db)
    report, _ = make_report(db, org_id)

    resp = client.get(f"/api/v1/intake/reports/{report.id}/original",
                      headers={"X-User-Email": outsider.email})

    assert resp.status_code == 404, resp.text


# --------------------------------------------------------------------------- #
# T3：方案域
# --------------------------------------------------------------------------- #
def test_cross_org_plan_detail_is_404(client, db, org_id):
    outsider = _outsider(db)
    plan = make_plan(db, org_id)

    resp = client.get(f"/api/v1/plans/{plan.id}", headers={"X-User-Email": outsider.email})

    assert resp.status_code == 404, resp.text


def test_cross_org_approve_404_and_no_side_effect(client, db, org_id):
    outsider = _outsider(db)
    plan = make_plan(db, org_id)
    audits_before = db.scalar(select(func.count()).select_from(AuditLog))

    resp = client.post(
        f"/api/v1/plans/{plan.id}/approve",
        json={"note": "越权签发"},
        headers={"X-User-Email": outsider.email},
    )

    assert resp.status_code == 404, resp.text
    db.expire_all()
    assert db.get(Plan, plan.id).status == PLAN_DRAFT
    assert db.scalar(select(func.count()).select_from(AuditLog)) == audits_before


def test_cross_org_reject_404_and_no_side_effect(client, db, org_id):
    outsider = _outsider(db)
    plan = make_plan(db, org_id)

    resp = client.post(
        f"/api/v1/plans/{plan.id}/reject",
        json={"reason": "越权退回"},
        headers={"X-User-Email": outsider.email},
    )

    assert resp.status_code == 404, resp.text
    db.expire_all()
    assert db.get(Plan, plan.id).status == PLAN_DRAFT


# --------------------------------------------------------------------------- #
# T4：指南域
# --------------------------------------------------------------------------- #
def test_cross_org_private_guideline_404(client, db, org_id):
    outsider = _outsider(db)
    guideline = make_guideline(db, org_id=org_id)

    resp = client.get(f"/api/v1/kb/guidelines/{guideline.id}",
                      headers={"X-User-Email": outsider.email})

    assert resp.status_code == 404, resp.text


def test_public_guideline_is_readable_by_both_orgs(client, db, org_id):
    public = make_guideline(db, org_id=None)
    outsider = _outsider(db)

    assert client.get(f"/api/v1/kb/guidelines/{public.id}").status_code == 200
    assert client.get(f"/api/v1/kb/guidelines/{public.id}",
                      headers={"X-User-Email": outsider.email}).status_code == 200


# --------------------------------------------------------------------------- #
# 评审补测：PRD C 点名但原用例没覆盖的跨机构面
# --------------------------------------------------------------------------- #
def test_cross_org_generate_with_foreign_revision_404(client, db, org_id):
    _report, revision = make_report(
        db, org_id, status=REPORT_EFFECTIVE, revision_status=REV_EFFECTIVE
    )
    outsider = _outsider(db)

    resp = client.post(
        "/api/v1/plans/generate",
        json={"revision_id": revision.id},
        headers={"X-User-Email": outsider.email},
    )

    assert resp.status_code == 404, resp.text


def test_cross_org_review_reads_404(client, db, org_id):
    report, _revision = make_report(db, org_id)
    customer = db.get(Customer, report.customer_id)
    outsider = _outsider(db)
    headers = {"X-User-Email": outsider.email}

    assert client.get(f"/api/v1/customers/{customer.id}/metric-trend",
                      headers=headers).status_code == 404
    assert client.get(f"/api/v1/customers/{customer.id}/review-diff",
                      headers=headers).status_code == 404


def test_cross_org_checkins_read_and_write_404(client, db, org_id):
    plan = make_plan(db, org_id, status="approved", with_task=True)
    task = db.scalars(select(PlanTask).where(PlanTask.plan_id == plan.id)).first()
    outsider = _outsider(db)
    headers = {"X-User-Email": outsider.email}

    assert client.get(f"/api/v1/plans/{plan.id}/checkins", headers=headers).status_code == 404
    resp = client.post(
        f"/api/v1/plans/{plan.id}/tasks/{task.id}/checkins",
        json={"checkin_date": "2026-09-08", "status": "done"},
        headers=headers,
    )
    assert resp.status_code == 404, resp.text
    assert db.scalars(
        select(PlanCheckin).where(PlanCheckin.plan_id == plan.id)
    ).all() == []


def test_cross_org_original_writes_denied_audit(client, db, org_id):
    outsider = _outsider(db)
    report, _ = make_report(db, org_id)

    resp = client.get(f"/api/v1/intake/reports/{report.id}/original",
                      headers={"X-User-Email": outsider.email})

    assert resp.status_code == 404, resp.text
    denied = db.scalars(
        select(AuditLog).where(
            AuditLog.action == "intake.view_original_denied",
            AuditLog.object_id == report.id,
        )
    ).all()
    assert len(denied) == 1, "越权查看原件必须留一条 denied 审计（且只留一条）"
