"""安全加固回归测试（/security-scan 后的修复项）。

对应报告：`.devflow/reviews/2026-11-22-security.md`。
这些不是"产品功能测试"，而是防止加固被无意回退：上传大小、重解析次数、页图像素上限、
Host 校验、KB 导入的机构归属。
"""
from __future__ import annotations

import io

import pytest
from PIL import Image
from sqlalchemy import select

from app.core.config import settings
from app.models.base import utcnow
from app.models.domain import Org
from app.modules.intake import service
from app.modules.intake.ocr import FakeOCR


def _scan_pdf() -> bytes:
    """1 页纯图片 PDF（扫描件形态）。"""
    image = Image.new("RGB", (600, 300), "white")
    buffer = io.BytesIO()
    image.save(buffer, format="PDF", resolution=150.0)
    return buffer.getvalue()


# --------------------------------------------------------------------------- #
# S1：上传体积上限
# --------------------------------------------------------------------------- #
def test_upload_over_size_limit_is_rejected(client, monkeypatch):
    monkeypatch.setattr(settings, "max_upload_mb", 1)
    payload = b"%PDF-1.4\n" + b"0" * (2 * 1024 * 1024)
    resp = client.post("/api/v1/intake/reports",
                       files={"file": ("big.pdf", payload, "application/pdf")})
    assert resp.status_code == 413, resp.text
    assert resp.json()["detail"]["code"] == "VALIDATION_FAILED"


# --------------------------------------------------------------------------- #
# S2：失败报告的自动重解析有次数上限（否则重传同一文件可无限触发付费 OCR）
# --------------------------------------------------------------------------- #
def test_failed_report_reparse_has_attempt_cap(db, org_id, monkeypatch):
    from app.core.errors import AppError
    from app.models.ops import Job
    from app.modules.intake import pipeline

    class _AlwaysFail:
        provider = "qwen"
        model = "qwen-vl-ocr"

        def __init__(self) -> None:
            self.calls = 0

        def recognize(self, png_pages):
            self.calls += 1
            raise AppError("OCR_FAILED", "模拟供应商 503", 503)

    failing = _AlwaysFail()
    monkeypatch.setattr(pipeline, "get_ocr", lambda: failing)
    data = _scan_pdf()

    for _ in range(6):  # 首次 + 5 次重传，最多允许 MAX_REPARSE_ATTEMPTS 次自动重跑
        try:
            service.create_report(db, org_id=org_id, customer_id=None, filename="scan.pdf",
                                  data=data, report_date=None)
        except AppError:
            db.rollback()
    # 每次尝试内部还有「单页失败重试 1 次」，所以调用数上限 = 尝试次数 × 2
    assert failing.calls <= (1 + settings.max_reparse_attempts) * 2, (
        f"重传同一失败文件触发了 {failing.calls} 次付费 OCR 调用，超过尝试上限"
    )
    assert failing.calls >= 2, "至少要真的重试过一次，否则「重新上传可重试」的文案是假的"


# --------------------------------------------------------------------------- #
# S3：页图渲染有像素上限（防止超大页把内存打爆）
# --------------------------------------------------------------------------- #
def test_render_page_images_caps_pixels(monkeypatch):
    import pymupdf

    from app.modules.intake.pdf import render_page_images

    monkeypatch.setattr(settings, "ocr_max_pixels", 2_000_000)
    doc = pymupdf.open()
    page = doc.new_page(width=4000, height=4000)  # 巨型页
    data = doc.tobytes()
    doc.close()

    images = render_page_images(data, [1])
    assert len(images) == 1
    rendered = Image.open(io.BytesIO(images[0]))
    assert rendered.width * rendered.height <= settings.ocr_max_pixels * 1.02


# --------------------------------------------------------------------------- #
# S4：Host 头校验（防 DNS rebinding 从恶意网页驱动本地服务）
# --------------------------------------------------------------------------- #
def test_foreign_host_header_is_rejected(client):
    ok = client.get("/health", headers={"Host": "127.0.0.1"})
    assert ok.status_code == 200
    bad = client.get("/health", headers={"Host": "evil.example.com"})
    assert bad.status_code == 400


# --------------------------------------------------------------------------- #
# S5：KB 导入不允许把指南写进别的机构
# --------------------------------------------------------------------------- #
def test_guideline_ingest_cannot_target_other_org(client, db, org_id):
    other = Org(id="org_sec_other", name="另一家机构", slug="sec-other-org")
    db.add(other)
    db.commit()

    resp = client.post("/api/v1/kb/guidelines", json={
        "title": f"跨机构导入尝试-{other.slug}",
        "publisher": "测试",
        "version": "v1",
        "text": "第1条 跨机构导入应被拒绝。",
        "org_id": other.id,
    })
    assert resp.status_code == 403, resp.text
    assert resp.json()["detail"]["code"] == "PERMISSION_DENIED"


# --------------------------------------------------------------------------- #
# S6：重新解析必须校验机构（新接口不能扩大已知的 org 缺口）
# --------------------------------------------------------------------------- #
def test_reparse_rejects_cross_org_report(db, org_id):
    from app.core.errors import AppError
    from app.models.domain import Customer
    from app.models.intake import ExamReport
    from app.modules.intake import service as intake

    other = Org(id="org_sec_reparse", name="另一家机构", slug="sec-reparse-org")
    db.add(other)
    db.flush()
    customer = Customer(org_id=other.id, name="别家客户", source_system="test")
    db.add(customer)
    db.flush()
    report = ExamReport(
        org_id=other.id, customer_id=customer.id, status="failed",
        file_key="test/x.pdf", file_sha256="sha-cross-org-reparse",
        received_at=utcnow(), error_code="OCR_FAILED",
    )
    db.add(report)
    db.commit()

    with pytest.raises(AppError) as excinfo:
        intake.reparse_report(db, report.id, org_id=org_id, actor_id="usr_test")
    assert excinfo.value.code == "NOT_FOUND"
    assert excinfo.value.status_code == 404


# --------------------------------------------------------------------------- #
# S7：上传要在读流时限制体积（不能先全量读进内存再判大小）
# --------------------------------------------------------------------------- #
def test_read_upload_limited_rejects_oversize_stream():
    from app.core.errors import AppError
    from app.modules.intake.router import _read_limited

    with pytest.raises(AppError) as excinfo:
        _read_limited(io.BytesIO(b"x" * (2 * 1024 * 1024)), limit_bytes=1024 * 1024)
    assert excinfo.value.status_code == 413
    assert excinfo.value.code == "VALIDATION_FAILED"


def test_read_upload_limited_returns_small_body():
    from app.modules.intake.router import _read_limited

    data = _read_limited(io.BytesIO(b"x" * 4096), limit_bytes=1024 * 1024)
    assert len(data) == 4096


# --------------------------------------------------------------------------- #
# S8：安全响应头（防 MIME 嗅探/点击劫持/引用泄漏）
# --------------------------------------------------------------------------- #
def test_security_headers_present(client):
    for path in ("/health", "/api/v1/intake/metrics/summary"):
        response = client.get(path)
        assert response.headers.get("x-content-type-options") == "nosniff"
        assert response.headers.get("x-frame-options") == "DENY"
        assert response.headers.get("referrer-policy") == "no-referrer"


def test_spa_csp_header(client):
    response = client.get("/")
    csp = response.headers.get("content-security-policy") or ""
    assert "default-src 'self'" in csp
    assert "script-src 'self'" in csp
    # 核对页 PDF.js 需要模块 worker（自托管），CSP 只放宽 worker-src，不放宽 script-src
    assert "worker-src 'self' blob:" in csp


# --------------------------------------------------------------------------- #
# S9：旧版检索页不能用 innerHTML 拼召回原文（同源存储型 XSS）
# --------------------------------------------------------------------------- #
def test_legacy_search_js_has_no_innerhtml():
    from pathlib import Path

    js = (Path(__file__).resolve().parents[1] / "static" / "js" / "page-search.js").read_text("utf-8")
    assert "innerHTML" not in js, "召回原文必须用 textContent 渲染，不能拼 HTML"
