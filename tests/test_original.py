"""核对页原件接口（T1）：inline PDF、org 边界、审计、下载开关。

为什么值得单独测：
- 原件是 PII，接口必须证明「本机构才能看」「看了要留痕」「默认不能下载」；
- 这些行为一旦回退，属于合规事故，不适合只靠人工验收。
"""
from __future__ import annotations

from sqlalchemy import select

from app.core.config import settings
from app.core.storage import get_storage
from app.models.base import utcnow
from app.models.domain import Customer
from app.models.intake import ExamReport
from app.models.ops import AuditLog


def _make_report_with_file(db, org_id: str, *, suffix: str = "orig") -> ExamReport:
    from app.modules.intake import service as intake

    report, _job, _created = intake.create_report(
        db, org_id=org_id, customer_id=None, filename=f"{suffix}.pdf",
        data=_good_pdf(), report_date=None,
    )
    db.commit()
    return report


def _good_pdf() -> bytes:
    import sys

    sys.path.insert(0, str(__import__("pathlib").Path(__file__).parent))
    from test_intake import REPORT_TEXT, _render_pdf  # noqa: PLC0415

    return _render_pdf(REPORT_TEXT)


def test_original_returns_inline_pdf_and_audits(client, db, org_id):
    report = _make_report_with_file(db, org_id, suffix="orig-inline")

    response = client.get(f"/api/v1/intake/reports/{report.id}/original")

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("application/pdf")
    assert response.headers["content-disposition"].startswith("inline")
    assert response.headers["cache-control"] == "no-store"
    assert response.content.startswith(b"%PDF")

    audits = db.scalars(
        select(AuditLog).where(
            AuditLog.action == "intake.view_original",
            AuditLog.object_id == report.id,
        )
    ).all()
    assert audits, "查看原件必须写审计（谁看了哪份报告）"
    assert audits[-1].actor_id


def test_original_cross_org_returns_404(client, db, org_id):
    from app.models.domain import Org

    other = Org(id="org_orig_other", name="另一家机构", slug="orig-other-org")
    db.add(other)
    db.flush()
    customer = Customer(org_id=other.id, name="别家客户", source_system="test")
    db.add(customer)
    db.flush()
    key = get_storage().save_bytes(_good_pdf(), prefix="reports", filename="other.pdf")
    report = ExamReport(
        org_id=other.id, customer_id=customer.id, status="extracted",
        file_key=key, file_sha256="sha-orig-cross-org", received_at=utcnow(),
    )
    db.add(report)
    db.commit()

    response = client.get(f"/api/v1/intake/reports/{report.id}/original")

    assert response.status_code == 404, "跨机构看原件必须 404（不暴露存在性）"


def test_original_missing_file_returns_404(client, db, org_id):
    from app.models.domain import Customer

    customer = Customer(org_id=org_id, name="缺文件客户", source_system="test")
    db.add(customer)
    db.flush()
    report = ExamReport(
        org_id=org_id, customer_id=customer.id, status="extracted",
        file_key="reports/does-not-exist.pdf", file_sha256="sha-orig-missing", received_at=utcnow(),
    )
    db.add(report)
    db.commit()

    response = client.get(f"/api/v1/intake/reports/{report.id}/original")

    assert response.status_code == 404
    assert response.json()["detail"]["code"] == "NOT_FOUND"


def test_original_download_flag_switches_to_attachment(client, db, org_id, monkeypatch):
    report = _make_report_with_file(db, org_id, suffix="orig-download")
    monkeypatch.setattr(settings, "allow_original_download", True)

    response = client.get(f"/api/v1/intake/reports/{report.id}/original")

    assert response.status_code == 200
    assert response.headers["content-disposition"].startswith("attachment")

def test_original_404_has_no_store(client, db, org_id):
    """错误分支也不能被浏览器缓存（404 响应同样要不缓存）。"""
    from app.models.domain import Customer

    customer = Customer(org_id=org_id, name="不缓存客户", source_system="test")
    db.add(customer)
    db.flush()
    report = ExamReport(
        org_id=org_id, customer_id=customer.id, status="extracted",
        file_key="reports/not-there.pdf", file_sha256="sha-orig-404-nostore", received_at=utcnow(),
    )
    db.add(report)
    db.commit()

    response = client.get(f"/api/v1/intake/reports/{report.id}/original")

    assert response.status_code == 404
    assert response.headers.get("cache-control") == "no-store"


def test_original_cross_org_is_audited_as_denied(client, db, org_id):
    """越权尝试要看得到痕迹（谁尝试看了哪份别家原件），但不返回文件内容。"""
    from app.models.domain import Org

    other = Org(id="org_orig_denied", name="另一家机构", slug="orig-denied-org")
    db.add(other)
    db.flush()
    customer = Customer(org_id=other.id, name="别家客户2", source_system="test")
    db.add(customer)
    db.flush()
    key = get_storage().save_bytes(_good_pdf(), prefix="reports", filename="denied.pdf")
    report = ExamReport(
        org_id=other.id, customer_id=customer.id, status="extracted",
        file_key=key, file_sha256="sha-orig-denied", received_at=utcnow(),
    )
    db.add(report)
    db.commit()

    response = client.get(f"/api/v1/intake/reports/{report.id}/original")
    assert response.status_code == 404

    denied = db.scalars(
        select(AuditLog).where(AuditLog.action == "intake.view_original_denied")
    ).all()
    assert denied, "越权查看尝试必须留审计（security event）"
    assert denied[-1].object_id == report.id
def test_original_storage_error_is_503_not_missing_404(client, db, org_id, monkeypatch):
    """对象存储 403/网络错误不能谎报成「原件丢失」；应返回 503 STORAGE_UNAVAILABLE。"""
    from app.modules.intake import service as intake

    report = _make_report_with_file(db, org_id, suffix="orig-storage-error")

    def boom(_key: str) -> bytes:
        raise RuntimeError("S3 AccessDenied")

    monkeypatch.setattr(intake.get_storage(), "read_bytes", boom)

    response = client.get(f"/api/v1/intake/reports/{report.id}/original")

    assert response.status_code == 503
    assert response.json()["detail"]["code"] == "STORAGE_UNAVAILABLE"