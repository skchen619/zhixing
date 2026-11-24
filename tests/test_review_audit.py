"""复评读取审计（T1）：两个 GET 成功各写一条 review.view，404/429 不写。"""
from __future__ import annotations

from sqlalchemy import func, select

from app.core.config import settings
from app.models.domain import User
from app.models.intake import REPORT_EFFECTIVE, REV_EFFECTIVE
from app.models.ops import AuditLog
from factories import make_member, make_org, make_report


def _review_audits(db, customer_id: str):
    return db.scalars(
        select(AuditLog).where(
            AuditLog.action == "review.view",
            AuditLog.object_id == customer_id,
        )
    ).all()


def _effective_customer(db, org_id: str) -> str:
    report, _revision = make_report(
        db, org_id, status=REPORT_EFFECTIVE, revision_status=REV_EFFECTIVE
    )
    return report.customer_id


def test_metric_trend_writes_review_view_audit(client, db, org_id):
    customer_id = _effective_customer(db, org_id)
    headers = {"X-User-Email": "consultant@example.com"}

    response = client.get(
        f"/api/v1/customers/{customer_id}/metric-trend?codes=M0&limit=3",
        headers=headers,
    )

    assert response.status_code == 200, response.text
    db.expire_all()
    rows = _review_audits(db, customer_id)
    assert len(rows) == 1, "一次成功的复评趋势读取必须写一条 review.view"
    row = rows[0]
    actor = db.scalar(select(User).where(User.email == "consultant@example.com"))
    assert row.actor_id == actor.id
    assert row.org_id == org_id
    assert row.object_type == "customer"
    assert row.after_json["endpoint"] == "metric-trend"
    assert row.after_json["codes"] == ["M0"]
    assert row.after_json["limit"] == 3


def test_review_diff_writes_review_view_audit(client, db, org_id):
    customer_id = _effective_customer(db, org_id)

    response = client.get(f"/api/v1/customers/{customer_id}/review-diff")

    assert response.status_code == 200, response.text
    db.expire_all()
    rows = _review_audits(db, customer_id)
    assert len(rows) == 1
    row = rows[0]
    assert row.after_json["endpoint"] == "review-diff"
    assert "codes" not in row.after_json


def test_audit_actor_follows_real_identity(client, db, org_id):
    """两个不同身份读两客户：审计 actor 必须分别是他们，而不是写死默认管理员。"""
    first_customer = _effective_customer(db, org_id)
    assert client.get(
        f"/api/v1/customers/{first_customer}/metric-trend",
        headers={"X-User-Email": "reviewer@example.com"},
    ).status_code == 200

    second_customer = _effective_customer(db, org_id)
    assert client.get(f"/api/v1/customers/{second_customer}/metric-trend").status_code == 200

    db.expire_all()
    reviewer = db.scalar(select(User).where(User.email == "reviewer@example.com"))
    admin = db.scalar(select(User).where(User.email == settings.demo_user_email))
    assert _review_audits(db, first_customer)[0].actor_id == reviewer.id
    assert _review_audits(db, second_customer)[0].actor_id == admin.id
    assert reviewer.id != admin.id


def test_cross_org_read_404_writes_no_audit(client, db, org_id):
    customer_id = _effective_customer(db, org_id)
    outsider = make_member(db, make_org(db))
    before = db.scalar(
        select(func.count()).select_from(AuditLog).where(AuditLog.action == "review.view")
    )

    response = client.get(
        f"/api/v1/customers/{customer_id}/metric-trend",
        headers={"X-User-Email": outsider.email},
    )

    assert response.status_code == 404, response.text
    db.expire_all()
    after = db.scalar(
        select(func.count()).select_from(AuditLog).where(AuditLog.action == "review.view")
    )
    assert after == before, "404 不能写 review.view"


def test_rate_limited_read_writes_no_audit(client, db, org_id, monkeypatch):
    customer_id = _effective_customer(db, org_id)
    monkeypatch.setattr(settings, "rate_limit_review_per_min", 1)

    first = client.get(f"/api/v1/customers/{customer_id}/metric-trend")
    assert first.status_code == 200
    db.expire_all()
    assert len(_review_audits(db, customer_id)) == 1

    second = client.get(f"/api/v1/customers/{customer_id}/review-diff")
    assert second.status_code == 429, second.text
    db.expire_all()
    assert len(_review_audits(db, customer_id)) == 1, "429 不能写 review.view"
