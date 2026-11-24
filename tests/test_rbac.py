"""多租户权限矩阵：身份、角色与 /me 契约（T1 起；T2–T4 在此追加矩阵用例）。"""
from __future__ import annotations

import uuid

import pytest
from sqlalchemy import select

from app.core.config import settings
from app.models.domain import User
from app.models.plan import PLAN_DRAFT, Plan, PlanTask
from factories import make_guideline, make_org, make_plan, make_report


def _me(client, email: str | None = None):
    headers = {"X-User-Email": email} if email else {}
    return client.get("/api/v1/me", headers=headers)


def test_me_returns_default_demo_admin(client, org):
    resp = _me(client)
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert set(body) == {"id", "email", "name", "role", "role_label", "org_id", "org_name"}
    assert body["email"] == settings.demo_user_email
    assert body["role"] == "admin"
    assert body["role_label"] == "管理员"
    assert body["org_id"] == org.id
    assert body["org_name"] == settings.demo_org_name


@pytest.mark.parametrize(
    ("email", "role", "label"),
    [
        ("consultant@example.com", "consultant", "咨询师"),
        ("reviewer@example.com", "reviewer", "审核"),
    ],
)
def test_me_reflects_seeded_demo_roles(client, email, role, label):
    resp = _me(client, email)
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["email"] == email
    assert body["role"] == role
    assert body["role_label"] == label
    assert body["org_id"]
    assert body["name"]


def test_me_unknown_email_is_404(client):
    resp = _me(client, "nobody@example.com")
    assert resp.status_code == 404
    assert resp.json()["detail"]["code"] == "NOT_FOUND"


def test_inactive_user_is_forbidden(client, db, org_id):
    user = User(
        org_id=org_id,
        email=f"inactive-{uuid.uuid4().hex[:8]}@example.com",
        name="停用咨询师",
        role="consultant",
        is_active=False,
    )
    db.add(user)
    db.commit()

    resp = _me(client, user.email)
    assert resp.status_code == 403, resp.text
    assert resp.json()["detail"]["code"] == "PERMISSION_DENIED"


# --------------------------------------------------------------------------- #
# T2：intake 写接口的角色矩阵（对象是否存在不影响 403：角色依赖先于对象查询）
# --------------------------------------------------------------------------- #
def test_reviewer_is_denied_intake_write_endpoints(client):
    headers = {"X-User-Email": "reviewer@example.com"}
    checks = {
        "upload": client.post(
            "/api/v1/intake/reports",
            files={"file": ("x.pdf", b"%PDF-1.4\n", "application/pdf")},
            headers=headers,
        ),
        "confirm-basic": client.post(
            "/api/v1/intake/reports/rep_missing/confirm-basic",
            json={"name": "无权限", "gender": "male"},
            headers=headers,
        ),
        "metrics": client.put(
            "/api/v1/intake/reports/rep_missing/metrics",
            json={"items": [{"metric_code": "M0", "action": "adopted"}]},
            headers=headers,
        ),
        "confirm-effective": client.post(
            "/api/v1/intake/reports/rep_missing/confirm-effective", headers=headers
        ),
        "reparse": client.post(
            "/api/v1/intake/reports/rep_missing/reparse", headers=headers
        ),
    }
    for name, resp in checks.items():
        assert resp.status_code == 403, f"{name}: {resp.status_code} {resp.text}"
        assert resp.json()["detail"]["code"] == "PERMISSION_DENIED"


def test_consultant_can_confirm_basic(client, db, org_id):
    report, _revision = make_report(db, org_id)

    resp = client.post(
        f"/api/v1/intake/reports/{report.id}/confirm-basic",
        json={"name": "王咨询", "gender": "male"},
        headers={"X-User-Email": "consultant@example.com"},
    )

    assert resp.status_code == 200, resp.text
    assert resp.json()["current_revision"]["status"] == "confirmed"


# --------------------------------------------------------------------------- #
# T3：方案域角色矩阵
# --------------------------------------------------------------------------- #
def test_consultant_cannot_approve_plan(client, db, org_id):
    plan = make_plan(db, org_id)

    resp = client.post(
        f"/api/v1/plans/{plan.id}/approve",
        json={"note": "咨询师不能自己签"},
        headers={"X-User-Email": "consultant@example.com"},
    )

    assert resp.status_code == 403, resp.text
    assert resp.json()["detail"]["code"] == "PERMISSION_DENIED"
    db.expire_all()
    assert db.get(Plan, plan.id).status == PLAN_DRAFT


def test_reviewer_can_approve_plan(client, db, org_id):
    plan = make_plan(db, org_id)

    resp = client.post(
        f"/api/v1/plans/{plan.id}/approve",
        json={"note": "审核通过"},
        headers={"X-User-Email": "reviewer@example.com"},
    )

    assert resp.status_code == 200, resp.text
    assert resp.json()["status"] == "approved"


def test_reviewer_cannot_checkin(client, db, org_id):
    plan = make_plan(db, org_id, status="approved", with_task=True)
    task = db.scalars(select(PlanTask).where(PlanTask.plan_id == plan.id)).first()

    resp = client.post(
        f"/api/v1/plans/{plan.id}/tasks/{task.id}/checkins",
        json={"checkin_date": "2026-09-08", "status": "done"},
        headers={"X-User-Email": "reviewer@example.com"},
    )

    assert resp.status_code == 403, resp.text
    assert resp.json()["detail"]["code"] == "PERMISSION_DENIED"


# --------------------------------------------------------------------------- #
# T4：kb / eval 角色矩阵
# --------------------------------------------------------------------------- #
def test_non_admin_cannot_ingest_guideline(client):
    for email in ("consultant@example.com", "reviewer@example.com"):
        resp = client.post(
            "/api/v1/kb/guidelines",
            json={"title": f"无权限指南-{email}", "text": "第1条 测试。", "version": "v1"},
            headers={"X-User-Email": email},
        )
        assert resp.status_code == 403, f"{email}: {resp.status_code} {resp.text}"
        assert resp.json()["detail"]["code"] == "PERMISSION_DENIED"


def test_admin_can_ingest_guideline(client):
    resp = client.post(
        "/api/v1/kb/guidelines",
        json={"title": "管理员导入的指南", "text": "第1条 测试条款内容。", "version": "v1"},
    )
    assert resp.status_code == 201, resp.text


def test_non_admin_cannot_use_eval(client):
    headers = {"X-User-Email": "reviewer@example.com"}
    checks = {
        "list": client.get("/api/v1/eval/runs", headers=headers),
        "report": client.get("/api/v1/eval/runs/run_missing/report", headers=headers),
        "create": client.post("/api/v1/eval/runs", json={"dataset_dir": "data/eval/base"},
                              headers=headers),
    }
    for name, resp in checks.items():
        assert resp.status_code == 403, f"{name}: {resp.status_code} {resp.text}"
        assert resp.json()["detail"]["code"] == "PERMISSION_DENIED"


def test_admin_can_list_eval_runs(client):
    assert client.get("/api/v1/eval/runs").status_code == 200


# --------------------------------------------------------------------------- #
# 评审补测：矩阵缺格 + 第二机构 seed + 错误码一致性
# --------------------------------------------------------------------------- #
def test_reviewer_cannot_generate_plan(client):
    resp = client.post(
        "/api/v1/plans/generate",
        json={"revision_id": "rev_missing"},
        headers={"X-User-Email": "reviewer@example.com"},
    )
    assert resp.status_code == 403, resp.text
    assert resp.json()["detail"]["code"] == "PERMISSION_DENIED"


def test_consultant_cannot_reject_plan(client):
    resp = client.post(
        "/api/v1/plans/pln_missing/reject",
        json={"reason": "咨询师不能退回"},
        headers={"X-User-Email": "consultant@example.com"},
    )
    assert resp.status_code == 403, resp.text
    assert resp.json()["detail"]["code"] == "PERMISSION_DENIED"


def test_admin_can_approve_plan(client, db, org_id):
    plan = make_plan(db, org_id)

    resp = client.post(f"/api/v1/plans/{plan.id}/approve", json={"note": "管理员代签"})

    assert resp.status_code == 200, resp.text
    assert resp.json()["status"] == "approved"


def test_consultant_can_walk_gates_2_and_3(client, db, org_id):
    report, _revision = make_report(db, org_id)
    headers = {"X-User-Email": "consultant@example.com"}

    resp = client.post(
        f"/api/v1/intake/reports/{report.id}/confirm-basic",
        json={"name": "王咨询", "gender": "male"},
        headers=headers,
    )
    assert resp.status_code == 200, resp.text

    metrics = resp.json()["current_revision"]["metrics"]
    resp = client.put(
        f"/api/v1/intake/reports/{report.id}/metrics",
        json={"items": [{"metric_code": item["metric_code"], "action": "adopted"} for item in metrics]},
        headers=headers,
    )
    assert resp.status_code == 200, resp.text

    resp = client.post(f"/api/v1/intake/reports/{report.id}/confirm-effective", headers=headers)
    assert resp.status_code == 200, resp.text
    assert resp.json()["report"]["status"] == "effective"


def test_importing_guideline_to_other_org_uses_permission_denied(client, db):
    org_b = make_org(db)

    resp = client.post(
        "/api/v1/kb/guidelines",
        json={"title": "越权导入指南", "text": "第1条 测试。", "version": "v1", "org_id": org_b.id},
    )

    assert resp.status_code == 403, resp.text
    assert resp.json()["detail"]["code"] == "PERMISSION_DENIED"


def test_second_org_demo_identity_is_seeded(client):
    resp = client.get("/api/v1/me", headers={"X-User-Email": "tenantb-admin@example.com"})

    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["role"] == "admin"
    assert body["org_name"] == "演示第二机构"


def test_sqlite_bootstrap_normalizes_legacy_health_manager(db, org_id):
    import uuid

    from app.core.bootstrap import normalize_legacy_roles

    user = User(
        org_id=org_id,
        email=f"legacy-{uuid.uuid4().hex[:8]}@example.com",
        name="旧角色用户",
        role="health_manager",
    )
    db.add(user)
    db.commit()

    normalize_legacy_roles()

    db.expire_all()
    assert db.get(User, user.id).role == "consultant"
