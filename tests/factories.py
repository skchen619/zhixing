"""测试数据工厂：只造最小 ORM 行，不走 intake/plan 业务链路（避免测试互相依赖）。"""
from __future__ import annotations

import datetime as dt
import uuid

from sqlalchemy.orm import Session

from app.models.base import utcnow
from app.models.domain import Customer, Org, User
from app.models.intake import (
    REPORT_EFFECTIVE,
    REPORT_EXTRACTED,
    REV_DRAFT,
    REV_EFFECTIVE,
    ExamReport,
    ExamRevision,
    MetricValue,
)
from app.models.plan import (
    CLAIM_VERIFIED,
    PLAN_DRAFT,
    Claim,
    Plan,
    PlanTask,
)


def make_org(db: Session, *, name: str = "测试机构", slug: str | None = None) -> Org:
    org = Org(name=name, slug=slug or f"t-{uuid.uuid4().hex[:10]}")
    db.add(org)
    db.commit()
    return org


def make_member(
    db: Session,
    org: Org,
    *,
    role: str = "admin",
    email: str | None = None,
    name: str = "测试用户",
    is_active: bool = True,
) -> User:
    user = User(
        org_id=org.id,
        email=email or f"{role}-{uuid.uuid4().hex[:10]}@example.com",
        name=name,
        role=role,
        is_active=is_active,
    )
    db.add(user)
    db.commit()
    return user


def make_report(
    db: Session,
    org_id: str,
    *,
    status: str = REPORT_EXTRACTED,
    revision_status: str | None = REV_DRAFT,
    metric_count: int = 5,
    page_count: int = 1,
) -> tuple[ExamReport, ExamRevision | None]:
    customer = Customer(
        org_id=org_id,
        name=f"测试客户-{uuid.uuid4().hex[:6]}",
        source_system="test",
        external_id=uuid.uuid4().hex,
    )
    db.add(customer)
    db.flush()
    report = ExamReport(
        org_id=org_id,
        customer_id=customer.id,
        status=status,
        file_key=f"test/{uuid.uuid4().hex}.pdf",
        file_sha256=uuid.uuid4().hex,
        received_at=utcnow(),
        page_count=page_count,
    )
    db.add(report)
    db.flush()

    revision: ExamRevision | None = None
    if revision_status is not None:
        revision = ExamRevision(
            report_id=report.id,
            rev_no=1,
            status=revision_status,
            extractor_version="test-v1",
        )
        db.add(revision)
        db.flush()
        for index in range(metric_count):
            db.add(
                MetricValue(
                    revision_id=revision.id,
                    metric_code=f"M{index}",
                    name_cn=f"指标{index}",
                    unit="",
                    value_num=1.0,
                    judgment="normal",
                    confidence=0.9,
                    review_status="pending",
                    source_quote="测试",
                    page_no=1,
                )
            )
    db.commit()
    return report, revision


def make_plan(
    db: Session,
    org_id: str,
    *,
    status: str = PLAN_DRAFT,
    verified_claim: bool = True,
    with_task: bool = False,
) -> Plan:
    """造一份可签发的方案（默认 draft + 一条 verified claim），不依赖 LLM/检索。"""
    report, revision = make_report(
        db,
        org_id,
        status=REPORT_EFFECTIVE,
        revision_status=REV_EFFECTIVE,
    )
    plan = Plan(
        org_id=org_id,
        customer_id=report.customer_id,
        revision_id=revision.id,
        status=status,
        summary="测试方案摘要",
        guideline_ids=["gdl_test"],
        start_date=dt.date(2026, 9, 8),
    )
    db.add(plan)
    db.flush()
    if verified_claim:
        db.add(Claim(
            plan_id=plan.id,
            seq=0,
            domain="diet",
            text="控制精制碳水与添加糖摄入",
            evidence_chunk_ids=["gdc_test"],
            metric_refs=[],
            status=CLAIM_VERIFIED,
            min_similarity=0.9,
        ))
    if with_task:
        db.add(PlanTask(
            plan_id=plan.id,
            week_no=1,
            day_no=1,
            domain="diet",
            title="任务 1",
            status="pending",
        ))
    db.commit()
    return plan


def make_guideline(db: Session, *, org_id: str | None, title: str | None = None,
                   version: str = "v1"):
    """走 kb 真实入库（切分 + fake embedding），返回 Guideline；org_id=None 表示平台公共指南。"""
    from app.modules.kb.service import ingest_guideline

    return ingest_guideline(
        db,
        org_id=org_id,
        title=title or f"测试指南-{uuid.uuid4().hex[:8]}",
        publisher="测试医学会",
        version=version,
        text="第1条 测试条款：保持健康生活方式，规律作息。\n",
    )
