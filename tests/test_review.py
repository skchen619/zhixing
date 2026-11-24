"""复评（T2）：指标趋势 + 两次生效修订对比；趋势判定按「到参考区间距离」。"""
from __future__ import annotations

import datetime as dt

import pytest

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
