"""SPA 需要的后端契约测试（T2）：报告列表 / 方案列表 / 工作台总览 / 失败报告重新解析。

这些接口是给 Vue 用的「只读聚合」，不是新业务能力：
- 列表必须分页式返回且倒序（前端表格直接渲染）；
- 总览必须一次拿全（避免前端打 5 个请求拼首屏）；
- 重新解析要有次数上限、且只对可重试错误码开放。
"""
from __future__ import annotations

import datetime as dt

import pytest
from sqlalchemy import select

from app.core.errors import AppError, ErrorCode
from app.models.base import utcnow
from app.models.domain import Customer
from app.models.intake import ExamReport, ExamRevision
from app.models.plan import CLAIM_VERIFIED, PLAN_APPROVED, Claim, Plan


# --------------------------------------------------------------------------- #
# 报告列表
# --------------------------------------------------------------------------- #
def test_reports_list_shape_and_order(db, org_id):
    from app.modules.intake import service as intake

    customer = Customer(org_id=org_id, name="列表测试客户", source_system="test")
    db.add(customer)
    db.flush()
    for index, status in enumerate(["parsed", "effective"]):
        db.add(ExamReport(
            org_id=org_id, customer_id=customer.id, status=status,
            file_key=f"test/{index}.pdf", file_sha256=f"sha-list-{index}",
            received_at=utcnow() - dt.timedelta(minutes=index), page_count=2,
        ))
    db.commit()

    items = intake.list_reports(db, org_id=org_id)
    assert items, "列表不能为空"
    # DB 跨用例复用，只挑本用例创建的两条验证排序（parsed 这条 received_at 更晚）
    mine = [row for row in items if row["customer_name"] == "列表测试客户"]
    assert [row["status"] for row in mine] == ["parsed", "effective"], "必须按收到时间倒序"
    first = mine[0]
    for key in ("id", "customer_name", "report_date", "status", "page_count",
                "metric_count", "pending_review", "created_at"):
        assert key in first, f"列表缺字段 {key}"


def test_reports_list_status_filter(db, org_id):
    from app.modules.intake import service as intake

    customer = db.scalar(select(Customer).limit(1))
    all_rows = intake.list_reports(db, org_id=org_id)
    effective_rows = intake.list_reports(db, org_id=org_id, status="effective")
    assert all(row["status"] == "effective" for row in effective_rows)
    assert len(effective_rows) <= len(all_rows)
    _ = customer


# --------------------------------------------------------------------------- #
# 方案列表
# --------------------------------------------------------------------------- #
def test_plans_list_shape(db, org_id):
    from app.modules.plan import service as plan_service

    customer = Customer(org_id=org_id, name="方案列表客户", source_system="test")
    db.add(customer)
    db.flush()
    report = ExamReport(org_id=org_id, customer_id=customer.id, status="effective",
                        file_key="test/plan-list.pdf", file_sha256="sha-plan-list",
                        received_at=utcnow())
    db.add(report)
    db.flush()
    revision = ExamRevision(report_id=report.id, rev_no=1, status="effective")
    db.add(revision)
    db.flush()
    plan = Plan(org_id=org_id, customer_id=customer.id, revision_id=revision.id,
                status=PLAN_APPROVED, prompt_version="v1", summary="列表测试")
    db.add(plan)
    db.flush()
    db.add(Claim(plan_id=plan.id, seq=1, domain="diet", text="有依据", status=CLAIM_VERIFIED,
                 evidence_chunk_ids=["chk_1"]))
    db.add(Claim(plan_id=plan.id, seq=2, domain="diet", text="待补依据", status="needs_human",
                 evidence_chunk_ids=[]))
    db.commit()

    items = plan_service.list_plans(db, org_id=org_id)
    row = next(item for item in items if item["id"] == plan.id)
    assert row["status"] == PLAN_APPROVED
    assert row["claim_count"] == 2
    assert row["verified_claim_count"] == 1
    assert row["customer_name"] == customer.name
    assert row["refused"] is False


# --------------------------------------------------------------------------- #
# 工作台总览
# --------------------------------------------------------------------------- #
def test_dashboard_overview_shape(db, org_id):
    from app.modules.dashboard import overview

    data = overview(db, org_id=org_id)
    assert set(data) >= {"reports", "plans", "citation", "cost", "recent_reports"}
    assert set(data["reports"]) >= {"total", "pending", "effective", "failed"}
    assert set(data["plans"]) >= {"total", "draft", "approved"}
    assert set(data["citation"]) >= {"verified", "total", "ratio"}
    assert set(data["cost"]) >= {"cny_7d", "calls_7d"}
    assert isinstance(data["recent_reports"], list)


# --------------------------------------------------------------------------- #
# 失败报告重新解析
# --------------------------------------------------------------------------- #
def test_reparse_failed_report_runs_pipeline(db, org_id, monkeypatch):
    """人工构造一份「旧流水线失败」的报告 + 好文件，重新解析后应变成 extracted/parsed。"""
    from app.modules.intake import service as intake

    jpeg_pdf = _good_pdf()
    report = _failed_report_with_job(db, org_id, jpeg_pdf, error_code=ErrorCode.EXTRACTION_FAILED)
    _ = monkeypatch  # 让真实解析链路跑（rules 抽 8 项，fake LLM 兜底）

    detail = intake.reparse_report(db, report.id, org_id=org_id)
    assert detail["report"]["status"] in ("extracted", "parsed")
    assert len(detail["current_revision"]["metrics"]) >= 5


def test_reparse_rejects_non_retryable_error(db, org_id):
    from app.modules.intake import service as intake

    report = _failed_report_with_job(db, org_id, _good_pdf(), error_code="SOMETHING_ELSE")
    with pytest.raises(AppError) as excinfo:
        intake.reparse_report(db, report.id, org_id=org_id)
    assert excinfo.value.code == ErrorCode.INVALID_STATE


def test_reparse_hits_attempt_cap(db, org_id):
    from app.modules.intake import service as intake

    report = _failed_report_with_job(db, org_id, _good_pdf(), error_code=ErrorCode.OCR_FAILED)
    # 构造「已经重试过很多次」的 job
    from app.models.ops import Job, JobStage

    job = db.scalar(select(Job).where(Job.related_id == report.id))
    for stage in db.scalars(select(JobStage).where(JobStage.job_id == job.id)).all():
        stage.attempts = 99
    db.commit()

    with pytest.raises(AppError) as excinfo:
        intake.reparse_report(db, report.id, org_id=org_id)
    assert excinfo.value.code == ErrorCode.INVALID_STATE


# --------------------------------------------------------------------------- #
# 构造工具
# --------------------------------------------------------------------------- #
def _good_pdf() -> bytes:
    """一份能被规则抽出 >5 项的文本 PDF（复用 intake 测试的渲染器）。"""
    import sys

    sys.path.insert(0, str(__import__("pathlib").Path(__file__).parent))
    from test_intake import REPORT_TEXT, _render_pdf  # noqa: PLC0415

    return _render_pdf(REPORT_TEXT)


def _failed_report_with_job(db, org_id, pdf_bytes: bytes, *, error_code: str):
    """造一份「文件已落盘、job 已失败」的旧报告，供重解析用例使用。"""
    from app.core.storage import get_storage

    customer = Customer(org_id=org_id, name="重解析测试", source_system="test")
    db.add(customer)
    db.flush()
    key = get_storage().save_bytes(pdf_bytes, prefix="reports", filename="reparse.pdf")
    report = ExamReport(
        org_id=org_id, customer_id=customer.id, status="failed",
        file_key=key, file_sha256=f"sha-reparse-{error_code}-{utcnow().timestamp()}",
        received_at=utcnow(), error_code=error_code,
    )
    db.add(report)
    db.flush()
    from app.core.jobs import ensure_stages, get_or_create_job

    job, _ = get_or_create_job(
        db, org_id=org_id, kind="report_parse",
        idempotency_key=f"report:{org_id}:{report.file_sha256}",
        related_type="exam_report", related_id=report.id,
    )
    ensure_stages(db, job, ["parse_pdf", "ocr", "extract", "validate"])

    job.status = "failed"
    job.error_code = error_code
    db.commit()
    return report


# --------------------------------------------------------------------------- #
# HTTP 层：SPA 会直接打的三个端点 + 重解析入口
# --------------------------------------------------------------------------- #
def test_spa_list_and_overview_endpoints(client):
    reports = client.get("/api/v1/intake/reports")
    assert reports.status_code == 200
    assert {"items", "total"} <= set(reports.json())

    plans = client.get("/api/v1/plans")
    assert plans.status_code == 200
    assert {"items", "total"} <= set(plans.json())

    overview = client.get("/api/v1/dashboard/overview")
    assert overview.status_code == 200
    assert {"reports", "plans", "citation", "cost", "recent_reports"} <= set(overview.json())


def test_reparse_endpoint_404_for_unknown_report(client):
    response = client.post("/api/v1/intake/reports/rep_missing/reparse")
    assert response.status_code == 404
    assert response.json()["detail"]["code"] == "NOT_FOUND"
def test_dashboard_citation_counts_not_reversed(db, org_id):
    """overview 的「已核验/总数」不能取反（曾把 3 条 claim 显示成 verified=3,total=2）。"""
    from app.modules.dashboard import overview

    data = overview(db, org_id=org_id)
    citation = data["citation"]
    assert citation["verified"] <= citation["total"], "已验证数不可能大于总数（说明解包顺序反了）"
    assert 0.0 <= citation["ratio"] <= 1.0


def test_plans_limit_is_validated(client):
    """SPA 传非法 limit 应该 422，而不是把整库都拉出来。"""
    response = client.get("/api/v1/plans?limit=9999")
    assert response.status_code == 422
def test_report_detail_includes_created_at(db, org_id):
    """详情页要能显示「上传于」，所以 detail.report 必须带 created_at（之前只有 received_at，前端显示 —）。"""
    from app.modules.intake import service as intake

    report, _job, _created = intake.create_report(
        db, org_id=org_id, customer_id=None, filename="detail-created.pdf",
        data=_good_pdf(), report_date=None,
    )
    db.commit()
    detail = intake.get_report_detail(db, report.id, org_id=org_id)
    assert detail["report"]["created_at"], "报告详情缺少 created_at"
    assert detail["report"]["received_at"]


def test_reparse_extracted_draft_report_reruns_pipeline(db, org_id):
    """已抽取但还没确认（draft）的旧报告也能「按当前规则重新解析」（旧规则少抽基础信息的补救路径）。"""
    from sqlalchemy import select as sa_select

    from app.models.ops import Job, JobStage
    from app.modules.intake import service as intake

    report, _job, _created = intake.create_report(
        db, org_id=org_id, customer_id=None, filename="reparse-extracted.pdf",
        data=_good_pdf(), report_date=None,
    )
    db.commit()
    db.refresh(report)
    assert report.status == "extracted"

    detail = intake.reparse_report(db, report.id, org_id=org_id)
    assert len(detail["current_revision"]["metrics"]) >= 5
    job = db.scalar(sa_select(Job).where(Job.related_id == report.id))
    extract_stage = db.scalar(sa_select(JobStage).where(
        JobStage.job_id == job.id, JobStage.name == "extract"))
    assert extract_stage.attempts >= 2, "重新解析应真正重跑 extract 阶段，而不是跳过 succeeded 阶段"