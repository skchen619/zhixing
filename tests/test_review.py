"""复评（T2）：指标趋势 + 两次生效修订对比；趋势判定按「到参考区间距离」。"""
from __future__ import annotations

import datetime as dt

import pytest
from sqlalchemy import select

from app.core.errors import AppError
from app.models.base import utcnow
from app.models.domain import Customer, Org
from app.models.intake import ExamReport, ExamRevision, MetricValue
from app.modules.review import service as review_service


def _customer(db, org_id: str, name: str = "复评客户") -> Customer:
    customer = Customer(org_id=org_id, name=name, source_system="test")
    db.add(customer)
    db.flush()
    return customer


def _revision(db, org_id: str, customer: Customer, report_date: dt.date,
              metrics: list[dict], *, status: str = "effective", rev_no: int = 1):
    import uuid

    report = ExamReport(
        org_id=org_id, customer_id=customer.id, status=status,
        file_key=f"reports/{uuid.uuid4().hex}.pdf",
        file_sha256=uuid.uuid4().hex, received_at=utcnow(), report_date=report_date,
    )
    db.add(report)
    db.flush()
    revision = ExamRevision(report_id=report.id, rev_no=rev_no, status=status)
    db.add(revision)
    db.flush()
    for item in metrics:
        db.add(MetricValue(revision_id=revision.id, **{
            "name_cn": item.get("name_cn", item["metric_code"]),
            "unit": item.get("unit", ""),
            "judgment": item.get("judgment", "normal"),
            "confidence": 1.0,
            **item,
        }))
    report.effective_revision_id = revision.id
    db.commit()
    return report, revision


def test_trend_only_effective_revisions_and_sorted(db, org_id):
    customer = _customer(db, org_id)
    _revision(db, org_id, customer, dt.date(2026, 6, 1), [
        {"metric_code": "fbg", "value_num": 7.2, "ref_low": 3.9, "ref_high": 6.1, "judgment": "high"},
    ])
    _revision(db, org_id, customer, dt.date(2026, 9, 1), [
        {"metric_code": "fbg", "value_num": 6.0, "ref_low": 3.9, "ref_high": 6.1, "judgment": "normal"},
    ])
    # draft 修订不应出现在趋势里
    _revision(db, org_id, customer, dt.date(2026, 9, 2), [
        {"metric_code": "fbg", "value_num": 9.9, "ref_low": 3.9, "ref_high": 6.1, "judgment": "high"},
    ], status="draft", rev_no=2)

    data = review_service.metric_trend(db, customer.id, org_id=org_id, codes=["fbg"])

    series = data["series"]["fbg"]
    assert len(series) == 2, "只应包含两份已生效修订"
    assert [point["value_num"] for point in series] == [7.2, 6.0]
    assert [point["report_date"] for point in series] == ["2026-06-01", "2026-09-01"]


def test_trend_codes_filter(db, org_id):
    customer = _customer(db, org_id)
    _revision(db, org_id, customer, dt.date(2026, 6, 1), [
        {"metric_code": "fbg", "value_num": 5.0, "ref_low": 3.9, "ref_high": 6.1},
        {"metric_code": "ua", "value_num": 300.0, "ref_low": 125.0, "ref_high": 350.0},
    ])

    data = review_service.metric_trend(db, customer.id, org_id=org_id, codes=["ua"])

    assert set(data["series"]) == {"ua"}


def test_diff_improved_worsened_flat(db, org_id):
    customer = _customer(db, org_id)
    _revision(db, org_id, customer, dt.date(2026, 6, 1), [
        {"metric_code": "fbg", "value_num": 7.3, "ref_low": 3.9, "ref_high": 6.1, "judgment": "high"},
        {"metric_code": "ua", "value_num": 420.0, "ref_low": 125.0, "ref_high": 350.0, "judgment": "high"},
        {"metric_code": "hdl", "value_num": 1.0, "ref_low": 1.0, "ref_high": 2.0, "judgment": "normal"},
    ])
    _revision(db, org_id, customer, dt.date(2026, 9, 1), [
        {"metric_code": "fbg", "value_num": 6.1, "ref_low": 3.9, "ref_high": 6.1, "judgment": "normal"},
        {"metric_code": "ua", "value_num": 480.0, "ref_low": 125.0, "ref_high": 350.0, "judgment": "high"},
        {"metric_code": "hdl", "value_num": 1.2, "ref_low": 1.0, "ref_high": 2.0, "judgment": "normal"},
    ])

    diff = review_service.review_diff(db, customer.id, org_id=org_id)

    assert diff["available"] is True
    by_code = {item["metric_code"]: item for item in diff["items"]}
    assert by_code["fbg"]["trend"] == "improved"
    assert by_code["fbg"]["delta"] == pytest.approx(-1.2)
    assert by_code["ua"]["trend"] == "worsened"
    assert by_code["hdl"]["trend"] == "flat"


def test_diff_new_missing_unknown(db, org_id):
    customer = _customer(db, org_id)
    _revision(db, org_id, customer, dt.date(2026, 6, 1), [
        {"metric_code": "fbg", "value_num": 5.0, "ref_low": 3.9, "ref_high": 6.1},
        {"metric_code": "missing_code", "value_num": 1.0, "ref_low": 0.0, "ref_high": 2.0},
        {"metric_code": "no_ref", "value_num": 10.0},
    ])
    _revision(db, org_id, customer, dt.date(2026, 9, 1), [
        {"metric_code": "fbg", "value_num": 5.2, "ref_low": 3.9, "ref_high": 6.1},
        {"metric_code": "new_code", "value_num": 3.0, "ref_low": 0.0, "ref_high": 5.0},
        {"metric_code": "no_ref", "value_num": 12.0},
    ])

    diff = review_service.review_diff(db, customer.id, org_id=org_id)
    by_code = {item["metric_code"]: item for item in diff["items"]}

    assert by_code["new_code"]["trend"] == "new"
    assert by_code["missing_code"]["trend"] == "missing"
    assert by_code["no_ref"]["trend"] == "unknown"
    assert by_code["no_ref"]["before"] == 10.0
    assert by_code["no_ref"]["after"] == 12.0


def test_diff_requires_two_effective_revisions(db, org_id):
    customer = _customer(db, org_id)
    _revision(db, org_id, customer, dt.date(2026, 9, 1), [
        {"metric_code": "fbg", "value_num": 5.0, "ref_low": 3.9, "ref_high": 6.1},
    ])

    diff = review_service.review_diff(db, customer.id, org_id=org_id)

    assert diff["available"] is False
    assert "两份" in diff["reason"]


def test_review_rejects_cross_org_customer(db, org_id):
    other = Org(id="org_review_other", name="别家机构", slug="review-other")
    db.add(other)
    db.flush()
    customer = _customer(db, other.id, "别家复评客户")

    with pytest.raises(AppError) as excinfo:
        review_service.metric_trend(db, customer.id, org_id=org_id)
    assert excinfo.value.status_code == 404


def test_review_api_endpoints(client, db, org_id):
    customer = _customer(db, org_id)
    _revision(db, org_id, customer, dt.date(2026, 6, 1), [
        {"metric_code": "fbg", "value_num": 7.3, "ref_low": 3.9, "ref_high": 6.1},
    ])
    _revision(db, org_id, customer, dt.date(2026, 9, 1), [
        {"metric_code": "fbg", "value_num": 6.1, "ref_low": 3.9, "ref_high": 6.1},
    ])

    trend = client.get(f"/api/v1/customers/{customer.id}/metric-trend?codes=fbg")
    assert trend.status_code == 200, trend.text
    assert len(trend.json()["series"]["fbg"]) == 2

    diff = client.get(f"/api/v1/customers/{customer.id}/review-diff")
    assert diff.status_code == 200, diff.text
    assert diff.json()["available"] is True
    assert diff.json()["items"][0]["trend"] == "improved"

def test_diff_cross_side_is_unknown(db, org_id):
    """高→低跨越参考区间两侧（如血糖 7.3 掉到 3.0）不能简单判「改善」。"""
    customer = _customer(db, org_id, "跨侧客户")
    _revision(db, org_id, customer, dt.date(2026, 6, 1), [
        {"metric_code": "fbg", "value_num": 7.3, "ref_low": 3.9, "ref_high": 6.1, "judgment": "high"},
    ])
    _revision(db, org_id, customer, dt.date(2026, 9, 1), [
        {"metric_code": "fbg", "value_num": 3.0, "ref_low": 3.9, "ref_high": 6.1, "judgment": "low"},
    ])

    diff = review_service.review_diff(db, customer.id, org_id=org_id)
    item = diff["items"][0]
    assert item["trend"] == "unknown"
    assert "方向不明确" in item["reason"]


def test_diff_unit_mismatch_is_unknown_without_delta(db, org_id):
    """同一指标单位变了（mg/dL vs umol/L）时，delta/趋势都不能硬算。"""
    customer = _customer(db, org_id, "单位客户")
    _revision(db, org_id, customer, dt.date(2026, 6, 1), [
        {"metric_code": "ua", "value_num": 7.0, "unit": "mg/dL", "ref_low": 3.5, "ref_high": 7.2},
    ])
    _revision(db, org_id, customer, dt.date(2026, 9, 1), [
        {"metric_code": "ua", "value_num": 420.0, "unit": "umol/L", "ref_low": 125.0, "ref_high": 350.0},
    ])

    diff = review_service.review_diff(db, customer.id, org_id=org_id)
    item = diff["items"][0]
    assert item["trend"] == "unknown"
    assert item["delta"] is None
    assert "单位不一致" in item["reason"]


def test_two_uploads_same_person_merge_to_one_customer(db, org_id):
    """同一客户上传两次体检：抽到同名后应合并到同一个客户，否则复评永远没有两次修订。"""
    import sys

    from app.modules.intake import service as intake
    from test_intake import REPORT_TEXT, _render_pdf

    def variant(marker: str) -> bytes:
        return _render_pdf(REPORT_TEXT.replace("SYN-EXAM-20260901-001", marker))

    first, _job1, _created1 = intake.create_report(
        db, org_id=org_id, customer_id=None, filename="merge-1.pdf",
        data=variant("SYN-EXAM-20260901-111"), report_date=None,
    )
    second, _job2, _created2 = intake.create_report(
        db, org_id=org_id, customer_id=None, filename="merge-2.pdf",
        data=variant("SYN-EXAM-20260901-222"), report_date=None,
    )
    db.commit()

    assert first.customer_id == second.customer_id, "同名客户应合并为同一 customer"
    from sqlalchemy import func as sa_func

    from app.models.domain import Customer

    count = db.scalar(
        select(sa_func.count()).select_from(Customer).where(
            Customer.org_id == org_id, Customer.name == "林知远"
        )
    )
    assert count == 1

def test_sync_customer_does_not_merge_homonym_with_different_birth(db, org_id):
    """同名不同出生日期不能合并（保护同名人 A/B 的档案不被混在一起）。"""
    from types import SimpleNamespace

    from app.modules.intake.pipeline import _sync_customer_from_draft
    from app.models.base import utcnow
    from app.models.domain import Customer
    from app.models.intake import ExamReport

    existing = Customer(
        org_id=org_id, name="张伟", gender="male", birth_date=dt.date(1988, 3, 12),
        source_system="upload", note="auto:from_report",
    )
    db.add(existing)
    placeholder = Customer(
        org_id=org_id, name="待确认客户-abc123", gender="unknown",
        source_system="upload", note="auto:from_report",
    )
    db.add(placeholder)
    db.flush()
    report = ExamReport(
        org_id=org_id, customer_id=placeholder.id, status="extracted",
        file_key="reports/homonym.pdf", file_sha256="sha-homonym-1", received_at=utcnow(),
    )
    db.add(report)
    db.commit()

    draft = SimpleNamespace(basic=SimpleNamespace(
        name="张伟", gender="male", birth_date=dt.date(1990, 1, 1), report_date=None,
    ))
    _sync_customer_from_draft(db, report, draft)
    db.commit()

    assert report.customer_id != existing.id, "出生日期不同不能合并到老客户"
def test_sync_customer_does_not_merge_when_existing_birth_missing(db, org_id):
    """本次抽到生日、老客户生日为空时也不合并（宁可多一份档案，也不混人）。"""
    from types import SimpleNamespace

    from app.modules.intake.pipeline import _sync_customer_from_draft
    from app.models.base import utcnow
    from app.models.domain import Customer
    from app.models.intake import ExamReport

    existing = Customer(
        org_id=org_id, name="李娜", gender="female", birth_date=None,
        source_system="upload", note="auto:from_report",
    )
    placeholder = Customer(
        org_id=org_id, name="待确认客户-def456", gender="unknown",
        source_system="upload", note="auto:from_report",
    )
    db.add_all([existing, placeholder])
    db.flush()
    report = ExamReport(
        org_id=org_id, customer_id=placeholder.id, status="extracted",
        file_key="reports/merge2.pdf", file_sha256="sha-merge-2", received_at=utcnow(),
    )
    db.add(report)
    db.commit()

    draft = SimpleNamespace(basic=SimpleNamespace(
        name="李娜", gender="female", birth_date=dt.date(1992, 5, 20), report_date=None,
    ))
    _sync_customer_from_draft(db, report, draft)
    db.commit()

    assert report.customer_id != existing.id