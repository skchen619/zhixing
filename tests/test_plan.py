"""plan 模块测试：无依据拒答、有依据生成 28 天任务、签发冻结快照、退回作废。

测试数据自己造：直接插 Customer/ExamReport/ExamRevision/MetricValue，不依赖 intake 模块与 alembic；
指南用 kb 服务真实入库，检索向量用 fake LLM 现算，保证「检索 → 校验 → 落库」是真实链路。
"""
from __future__ import annotations

import datetime as dt
import uuid

import pytest
from sqlalchemy import select

from app.core.config import settings
from app.core.errors import AppError, ErrorCode
from app.llm.base import LLMResult
from app.models.base import utcnow
from app.models.domain import Customer
from app.models.intake import (
    REPORT_EFFECTIVE,
    REV_DRAFT,
    REV_EFFECTIVE,
    ExamReport,
    ExamRevision,
    MetricValue,
)
from app.models.ops import AuditLog
from app.models.plan import (
    CLAIM_NEEDS_HUMAN,
    CLAIM_VERIFIED,
    PLAN_APPROVED,
    PLAN_DRAFT,
    PLAN_SUPERSEDED,
    Claim,
    Plan,
    PlanTask,
)
from app.modules.kb.retriever import retrieve
from app.modules.kb.service import ingest_guideline
from app.modules.plan import generator, service
from app.modules.plan.schemas import ClaimOut, PlanDraftSchema

START = dt.date(2026, 1, 5)
PLAN_QUERY = "脂肪酸结合蛋白偏高 甘油三酯偏高 生活方式干预建议"

# 含「脂肪酸结合蛋白」这种数据库里不会撞车的词，保证本测试的指南一定能被召回且排前
GUIDELINE_TEXT = """## 第二章 代谢综合征生活方式干预

第1条 脂肪酸结合蛋白偏高与甘油三酯偏高的体检人群，生活方式干预建议：控制精制碳水与添加糖摄入，增加膳食纤维，主食粗细搭配。

第2条 建议每周至少 150 分钟中等强度有氧运动，并保持健康体重。
"""

METRICS = [("LIPA", "脂肪酸结合蛋白", "high"), ("TG", "甘油三酯", "high")]


# --------------------------------------------------------------------------- #
# 测试数据 / 桩模型
# --------------------------------------------------------------------------- #
def _make_revision(db, org_id, *, status: str = REV_EFFECTIVE) -> tuple[ExamRevision, ExamReport]:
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
        status=REPORT_EFFECTIVE,
        file_key="test/report.pdf",
        file_sha256=uuid.uuid4().hex,
        received_at=utcnow(),
        page_count=1,
    )
    db.add(report)
    db.flush()
    revision = ExamRevision(
        report_id=report.id, rev_no=1, status=status, extractor_version="test-v1"
    )
    db.add(revision)
    db.flush()
    for metric_code, name_cn, judgment in METRICS:
        db.add(
            MetricValue(
                revision_id=revision.id,
                metric_code=metric_code,
                name_cn=name_cn,
                unit="",
                value_num=45.0,
                judgment=judgment,
                confidence=0.99,
                review_status="adopted",
                source_quote=f"{name_cn} 偏高",
                page_no=1,
            )
        )
    db.commit()
    return revision, report


def _ingest_matching_guideline(db, org_id):
    return ingest_guideline(
        db,
        org_id=org_id,
        title=f"代谢综合征干预指南-{uuid.uuid4().hex[:8]}",
        publisher="测试医学会",
        version="v1",
        text=GUIDELINE_TEXT,
    )


def _find_recalled_chunk_id(db, org_id, guideline_id: str) -> str:
    """算出 generate_plan 将要拿到的同一批检索结果里的本指南 chunk_id（桩模型必须引用真实 id）。"""
    retrieval = retrieve(db, org_id=org_id, query=PLAN_QUERY)
    for hit in retrieval.hits:
        if hit.guideline_id == guideline_id:
            return hit.chunk_id
    raise AssertionError("示例指南没有被召回：检索链路或测试数据有问题")


class _StubPlanLLM:
    """只替掉 generator 用的 chat_structured；检索仍走真实 fake embedder，保持链路真实。"""

    provider = "stub"
    model = "stub-plan-v1"

    def __init__(self, evidence_chunk_id: str) -> None:
        self._evidence = evidence_chunk_id

    def chat_structured(self, user, schema, system="", max_retries=1):  # noqa: ANN001
        draft = PlanDraftSchema(
            summary="控制精制碳水、规律有氧运动，4 周后复查脂肪酸结合蛋白与甘油三酯。",
            claims=[
                ClaimOut(
                    text="主食替换为全谷物，限制含糖饮料与酒精。",
                    domain="diet",
                    metric_refs=["TG"],
                    evidence_chunk_ids=[self._evidence],
                ),
                # 无依据的建议：应转 needs_human，而不是被当真
                ClaimOut(
                    text="每周 150 分钟中等强度有氧运动。",
                    domain="exercise",
                    metric_refs=[],
                    evidence_chunk_ids=[],
                ),
            ],
        )
        result = LLMResult(
            text=draft.model_dump_json(),
            provider=self.provider,
            model=self.model,
            input_tokens=200,
            output_tokens=120,
            latency_ms=5,
        )
        return draft, result

    def embed(self, texts):  # pragma: no cover - generator 不该自己 embed
        raise AssertionError("generator 不应直接调用 embed")


def _generate(db, org_id, monkeypatch, *, with_evidence: bool = True):
    revision, _report = _make_revision(db, org_id)
    # 检索 top_k 放大到 20：让测试不依赖「库里是否有其它指南把前 5 名挤满」
    monkeypatch.setattr(settings, "retrieval_top_k", 20)

    if not with_evidence:
        # 把阈值调到 2.0：不管库里有什么指南都不可能达标 → 稳定命中「无依据拒答」分支
        monkeypatch.setattr(settings, "retrieval_min_score", 2.0)
        plan = generator.generate_plan(
            db, org_id=org_id, revision_id=revision.id, start_date=START
        )
        return plan, revision

    guideline = _ingest_matching_guideline(db, org_id)
    evidence_chunk_id = _find_recalled_chunk_id(db, org_id, guideline.id)
    monkeypatch.setattr(generator, "get_llm", lambda: _StubPlanLLM(evidence_chunk_id))
    plan = generator.generate_plan(
        db, org_id=org_id, revision_id=revision.id, start_date=START
    )
    return plan, revision


# --------------------------------------------------------------------------- #
# 生成：无依据 → 拒答
# --------------------------------------------------------------------------- #
def test_generate_plan_refuses_when_retrieval_score_below_threshold(db, org_id, monkeypatch):
    plan, _revision = _generate(db, org_id, monkeypatch, with_evidence=False)

    assert plan.status == PLAN_DRAFT
    assert plan.refusal_reason, "检索分不达标必须拒答"
    assert "NO_EVIDENCE" in plan.refusal_reason
    assert plan.snapshot_json["refused"] is True
    assert (
        db.scalars(select(Claim).where(Claim.plan_id == plan.id)).all() == []
    ), "拒答方案不得产出 claims"
    assert (
        db.scalars(select(PlanTask).where(PlanTask.plan_id == plan.id)).all() == []
    ), "拒答方案不得产出任务"

    # 拒答草稿也不能签发：签发等于放行「无依据建议」
    with pytest.raises(AppError) as exc_info:
        service.approve_plan(db, plan.id, org_id=org_id, actor_id="usr_test")
    assert exc_info.value.code == ErrorCode.INVALID_STATE
    assert exc_info.value.status_code == 400


def test_generate_plan_requires_effective_revision(db, org_id):
    revision, _report = _make_revision(db, org_id, status=REV_DRAFT)

    with pytest.raises(AppError) as exc_info:
        generator.generate_plan(db, org_id=org_id, revision_id=revision.id, start_date=START)

    assert exc_info.value.code == ErrorCode.INVALID_STATE


# --------------------------------------------------------------------------- #
# 生成：有依据 → claims 全部可解释 + 28 天任务
# --------------------------------------------------------------------------- #
def test_generate_plan_with_evidence_writes_claims_and_28_days_tasks(db, org_id, monkeypatch):
    plan, _revision = _generate(db, org_id, monkeypatch)

    assert plan.status == PLAN_DRAFT
    assert plan.refusal_reason is None
    assert plan.summary

    claims = db.scalars(
        select(Claim).where(Claim.plan_id == plan.id).order_by(Claim.seq)
    ).all()
    assert claims, "有依据时必须产出 claims"
    assert {claim.status for claim in claims} <= {CLAIM_VERIFIED, CLAIM_NEEDS_HUMAN}
    verified = [claim for claim in claims if claim.status == CLAIM_VERIFIED]
    needs_human = [claim for claim in claims if claim.status == CLAIM_NEEDS_HUMAN]
    assert verified and needs_human, "真实引用应 verified，无依据那条应转 needs_human"
    assert verified[0].evidence_chunk_ids, "verified claim 必须挂真实 chunk_id"
    assert verified[0].min_similarity is not None
    assert verified[0].min_similarity >= settings.citation_min_similarity
    # 被拒/未通过的 claim 不落 claim 表，但生成元数据里的检索分要可复盘
    assert plan.snapshot_json["rejected_claims"] == []

    tasks = db.scalars(
        select(PlanTask)
        .where(PlanTask.plan_id == plan.id)
        .order_by(PlanTask.week_no, PlanTask.day_no)
    ).all()
    assert len(tasks) == 28, "W1D1 ~ W4D7 必须是 28 条"
    expected_dates = [START + dt.timedelta(days=index) for index in range(28)]
    assert [task.scheduled_date for task in tasks] == expected_dates, "日期必须连续"
    assert [(task.week_no, task.day_no) for task in tasks] == [
        (index // 7 + 1, index % 7 + 1) for index in range(28)
    ]
    assert {task.domain for task in tasks} == {"diet", "exercise", "sleep", "monitor"}
    assert {task.status for task in tasks} == {"pending"}
    # 有对应 claim 的任务要挂 claim_id，标题从 claim 派生，保证任务与依据对得上
    linked = [task for task in tasks if task.claim_id is not None]
    assert linked
    assert any(("全谷物" in task.title) for task in linked)


# --------------------------------------------------------------------------- #
# 门禁 4：签发 / 退回
# --------------------------------------------------------------------------- #
def test_approve_plan_freezes_snapshot_and_blocks_double_approve(db, org_id, monkeypatch):
    plan, _revision = _generate(db, org_id, monkeypatch)

    approved = service.approve_plan(db, plan.id, org_id=org_id, actor_id="usr_approver",
                                    note="已人工核对")

    assert approved.status == PLAN_APPROVED
    assert approved.approved_by == "usr_approver"
    assert approved.approved_at is not None
    snapshot = approved.snapshot_json
    assert snapshot["summary"]
    claims = db.scalars(select(Claim).where(Claim.plan_id == plan.id)).all()
    verified = [claim for claim in claims if claim.status == CLAIM_VERIFIED]
    excluded = [claim for claim in claims if claim.status != CLAIM_VERIFIED]
    # 签发快照只冻结「有可核验引用」的建议：无依据的 claim 不能借签发流到客户手里
    assert len(snapshot["claims"]) == len(verified)
    assert snapshot["excluded_claims_count"] == len(excluded)
    assert all(item["status"] == CLAIM_VERIFIED for item in snapshot["claims"])
    assert snapshot["tasks"], "任务要冻结进快照"
    assert len(snapshot["tasks"]) == 28
    assert snapshot["guideline_ids"], "快照要记住引用了哪些指南"
    assert snapshot["approved_at"] and snapshot["approved_by"] == "usr_approver"

    audit_rows = db.scalars(
        select(AuditLog).where(
            AuditLog.object_id == plan.id, AuditLog.action == "plan.approve"
        )
    ).all()
    assert audit_rows, "签发必须留审计日志"

    with pytest.raises(AppError) as exc_info:
        service.approve_plan(db, plan.id, org_id=org_id, actor_id="usr_approver")
    assert exc_info.value.code == ErrorCode.INVALID_STATE
    assert exc_info.value.status_code == 400


def test_approve_plan_rejects_when_no_verified_claim(db, org_id):
    """一条可核验引用都没有的方案，签发等于放行「无依据建议」，必须拦。"""
    revision, report = _make_revision(db, org_id)
    plan = Plan(
        org_id=org_id, customer_id=report.customer_id, revision_id=revision.id,
        status=PLAN_DRAFT, prompt_version="v1",
    )
    db.add(plan)
    db.flush()
    db.add(Claim(plan_id=plan.id, seq=1, domain="diet", text="多喝水",
                 evidence_chunk_ids=[], status=CLAIM_NEEDS_HUMAN))
    db.commit()

    with pytest.raises(AppError) as exc_info:
        service.approve_plan(db, plan.id, org_id=org_id, actor_id="usr_x")
    assert exc_info.value.code == ErrorCode.INVALID_STATE
    assert exc_info.value.status_code == 400


def test_approve_plan_second_signer_is_rejected(db, org_id, monkeypatch):
    """两个会话同时打开 draft 方案：第二个人签发必须失败，否则审计里会出现两个签发人。"""
    from app.core.db import SessionLocal

    plan, _revision = _generate(db, org_id, monkeypatch)
    session_a, session_b = SessionLocal(), SessionLocal()
    try:
        plan_a = session_a.get(Plan, plan.id)
        plan_b = session_b.get(Plan, plan.id)
        assert plan_a.status == PLAN_DRAFT and plan_b.status == PLAN_DRAFT

        service.approve_plan(session_b, plan_b.id, org_id=org_id, actor_id="usr_b")
        session_b.commit()

        with pytest.raises(AppError) as exc_info:
            service.approve_plan(session_a, plan_a.id, org_id=org_id, actor_id="usr_a")
        assert exc_info.value.code == ErrorCode.INVALID_STATE
    finally:
        session_a.close()
        session_b.close()


def test_reject_plan_marks_superseded_and_keeps_reason(db, org_id, monkeypatch):
    plan, _revision = _generate(db, org_id, monkeypatch)
    reason = "运动强度需要与康复科确认后再签发"

    rejected = service.reject_plan(db, plan.id, org_id=org_id, actor_id="usr_reviewer", reason=reason)

    assert rejected.status == PLAN_SUPERSEDED
    detail = service.get_plan(db, plan.id, org_id=org_id)
    assert detail["status"] == PLAN_SUPERSEDED
    assert detail["snapshot_json"]["rejects"][0]["reason"] == reason
    assert detail["snapshot_json"]["rejected_by"] == "usr_reviewer"
    assert len(detail["tasks"]) == 28, "退回不删除任务，历史可查"
    audit_rows = db.scalars(
        select(AuditLog).where(
            AuditLog.object_id == plan.id, AuditLog.action == "plan.reject"
        )
    ).all()
    assert audit_rows


def test_generate_plan_is_idempotent_per_revision(db, org_id, monkeypatch):
    """同一份生效修订重复生成方案：返回同一份草稿，不重复调模型、不堆矛盾草稿。"""
    revision, _report = _make_revision(db, org_id)
    monkeypatch.setattr(settings, "retrieval_min_score", 2.0)  # 走拒答分支，零模型调用

    first = generator.generate_plan(db, org_id=org_id, revision_id=revision.id, start_date=START)
    second = generator.generate_plan(db, org_id=org_id, revision_id=revision.id, start_date=START)

    assert first.id == second.id