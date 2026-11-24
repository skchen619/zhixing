"""方案查询、签发（门禁 4）与退回。

签发是整条链路唯一让 AI 产出「生效」的动作，所以这一层只做三件事：
1. 状态机守门：只有 draft 可签发，拒答草稿不可签发；
2. 冻结快照：把 summary/claims/tasks/guideline_ids/时间戳一次性写进 snapshot_json，
   之后报告再修订、指南再升级，都不会改变已签发方案的内容（合规与复盘都依赖这个不可变快照）；
3. 留审计：谁在什么时候签的、签之前是什么状态。
"""
from __future__ import annotations

from typing import Any

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.core.audit import log_audit
from app.core.errors import AppError, ErrorCode
from app.models.base import utcnow
from app.models.domain import Customer
from app.models.plan import (
    CLAIM_VERIFIED,
    PLAN_APPROVED,
    PLAN_DRAFT,
    PLAN_SUPERSEDED,
    Claim,
    Plan,
    PlanTask,
)
from app.modules.plan.schemas import PlanDetail


def get_plan(db: Session, plan_id: str, *, org_id: str) -> dict:
    """方案详情：claims 带引用校验状态（verified/needs_human），tasks 带 week/day 与日期。"""
    plan = _get_or_404(db, plan_id, org_id=org_id)
    claims = db.scalars(
        select(Claim).where(Claim.plan_id == plan_id).order_by(Claim.seq)
    ).all()
    tasks = db.scalars(
        select(PlanTask)
        .where(PlanTask.plan_id == plan_id)
        .order_by(PlanTask.week_no, PlanTask.day_no)
    ).all()
    detail = PlanDetail(
        id=plan.id,
        org_id=plan.org_id,
        customer_id=plan.customer_id,
        revision_id=plan.revision_id,
        status=plan.status,
        start_date=plan.start_date,
        summary=plan.summary,
        refusal_reason=plan.refusal_reason,
        guideline_ids=list(plan.guideline_ids or []),
        claims=[
            {
                "id": claim.id,
                "seq": claim.seq,
                "domain": claim.domain,
                "text": claim.text,
                "metric_refs": list(claim.metric_refs or []),
                "evidence_chunk_ids": list(claim.evidence_chunk_ids or []),
                "status": claim.status,
                "min_similarity": claim.min_similarity,
                "reject_reason": claim.reject_reason,
            }
            for claim in claims
        ],
        tasks=[_task_dict(task) for task in tasks],
        snapshot_json=plan.snapshot_json,
        approved_by=plan.approved_by,
        approved_at=plan.approved_at,
        created_at=plan.created_at,
    )
    return detail.model_dump()


def approve_plan(db: Session, plan_id: str, *, org_id: str, actor_id: str, note: str = "") -> Plan:
    """门禁 4：人工签发。校验状态 → 过滤无依据建议 → 冻结快照 → 原子改状态 → 写审计。

    审查发现并修掉的两个漏洞：
    1. 原实现把 `needs_human`（无依据）的 claim 也冻进快照 —— 签发等于让无依据建议流到客户手里。
       现在只冻结 `verified` 的 claim，其余记入 `excluded_claims`，一条 verified 都没有就拒绝签发。
    2. 原实现是「读状态 → 改状态 → commit」，两个窗口同时签发都会成功、审计里两个签发人。
       现在用条件 UPDATE（CAS）切状态，第二个签发者会收到 400。
    """
    plan = _get_or_404(db, plan_id, org_id=org_id)
    if plan.refusal_reason:
        # 拒答方案没有任何指南依据，签发等于放行「无依据建议」——这是产品的红线，必须拦住
        raise AppError(
            ErrorCode.INVALID_STATE,
            "该方案是拒答草稿（无指南依据），不能签发；请先补充指南或人工改写",
            400,
        )
    if plan.status != PLAN_DRAFT:
        raise AppError(
            ErrorCode.INVALID_STATE, f"只有 draft 方案可以签发，当前状态为 {plan.status}", 400
        )

    now = utcnow()
    previous = plan.snapshot_json or {}
    claims = db.scalars(
        select(Claim).where(Claim.plan_id == plan.id).order_by(Claim.seq)
    ).all()
    tasks = db.scalars(
        select(PlanTask)
        .where(PlanTask.plan_id == plan.id)
        .order_by(PlanTask.week_no, PlanTask.day_no)
    ).all()
    verified = [
        claim for claim in claims
        if claim.status == CLAIM_VERIFIED and claim.evidence_chunk_ids
    ]
    excluded = [claim for claim in claims if claim not in verified]
    if not verified:
        raise AppError(
            ErrorCode.INVALID_STATE,
            "方案里没有任何通过引用校验的建议（全部无依据或证据太弱），不能签发；请先补充指南或人工改写",
            400,
        )
    # 冻结快照：以「签发这一刻」的数据为准，后续修订/改模都不再影响已签发方案
    snapshot = {
        "summary": plan.summary,
        "claims": [_claim_dict(claim) for claim in verified],
        "excluded_claims": [
            {"id": claim.id, "seq": claim.seq, "status": claim.status,
             "reason": claim.reject_reason}
            for claim in excluded
        ],
        "excluded_claims_count": len(excluded),
        "tasks": [_task_snapshot(task) for task in tasks],
        "guideline_ids": list(plan.guideline_ids or []),
        "generated_at": previous.get("generated_at"),
        "rejected_claims": previous.get("rejected_claims", []),
        "approved_by": actor_id,
        "approved_at": now.isoformat(),
        "note": note,
    }
    # 条件更新：只有仍处于 draft 的那一次签发会成功，其余并发者拿 0 行 → 明确报冲突
    updated = db.execute(
        update(Plan)
        .where(Plan.id == plan.id, Plan.status == PLAN_DRAFT)
        .values(status=PLAN_APPROVED, approved_by=actor_id, approved_at=now, snapshot_json=snapshot)
    ).rowcount
    if not updated:
        db.rollback()
        raise AppError(
            ErrorCode.INVALID_STATE,
            "该方案已被其他人签发或状态已变化，请刷新后重试",
            400,
        )
    log_audit(
        db,
        org_id=plan.org_id,
        action="plan.approve",
        object_type="plan",
        object_id=plan.id,
        actor_id=actor_id,
        before={"status": PLAN_DRAFT},
        after={"status": PLAN_APPROVED, "snapshot_frozen": True, "note": note,
               "verified_claims": len(verified), "excluded_claims": len(excluded)},
    )
    db.commit()
    db.refresh(plan)
    return plan


def reject_plan(db: Session, plan_id: str, *, org_id: str, actor_id: str, reason: str) -> Plan:
    """退回。状态用 superseded 而不是新增 rejected 值——理由见函数内注释。"""
    plan = _get_or_404(db, plan_id, org_id=org_id)
    reason = (reason or "").strip()
    if not reason:
        raise AppError(ErrorCode.VALIDATION_FAILED, "退回必须填写原因，便于复盘与追责", 400)
    if plan.status not in (PLAN_DRAFT, PLAN_APPROVED):
        raise AppError(
            ErrorCode.INVALID_STATE, f"当前状态 {plan.status} 不能退回", 400
        )

    before_status = plan.status
    now = utcnow()
    snapshot = dict(plan.snapshot_json or {})
    history = list(snapshot.get("rejects") or [])
    history.append({"reason": reason, "actor_id": actor_id, "at": now.isoformat()})
    snapshot["rejects"] = history
    snapshot["rejected_by"] = actor_id
    snapshot["rejected_at"] = now.isoformat()
    plan.snapshot_json = snapshot

    # 为什么用 superseded：
    # 门禁状态机是地基 models.plan 定义的（本模块不可改），没有 rejected 这个值；
    # 而 superseded 的业务语义正是「该方案已被作废/取代，但历史仍可查」——
    # 退回就是「这一版作废、等待重新生成或人工改写」。硬造一个新枚举值会让状态机出现
    # 两个「不可用」状态，下游 if 判断容易漏，且需要迁移/改模型，收益为负。
    plan.status = PLAN_SUPERSEDED
    log_audit(
        db,
        org_id=plan.org_id,
        action="plan.reject",
        object_type="plan",
        object_id=plan.id,
        actor_id=actor_id,
        before={"status": before_status},
        after={"status": PLAN_SUPERSEDED, "reason": reason},
    )
    db.commit()
    return plan


# --------------------------------------------------------------------------- #
# 内部工具
# --------------------------------------------------------------------------- #
def _get_or_404(db: Session, plan_id: str, *, org_id: str) -> Plan:
    plan = db.get(Plan, plan_id)
    if plan is None or plan.org_id != org_id:
        # 跨机构与不存在同一形状，不泄露存在性
        raise AppError(ErrorCode.NOT_FOUND, "方案不存在", 404)
    return plan


def _claim_dict(claim: Claim) -> dict:
    return {
        "id": claim.id,
        "seq": claim.seq,
        "domain": claim.domain,
        "text": claim.text,
        "metric_refs": list(claim.metric_refs or []),
        "evidence_chunk_ids": list(claim.evidence_chunk_ids or []),
        "status": claim.status,
        "min_similarity": claim.min_similarity,
        "reject_reason": claim.reject_reason,
    }


def _task_dict(task: PlanTask) -> dict:
    return {
        "id": task.id,
        "week_no": task.week_no,
        "day_no": task.day_no,
        "scheduled_date": task.scheduled_date,
        "domain": task.domain,
        "title": task.title,
        "detail": task.detail,
        "metric_codes": list(task.metric_codes or []),
        "claim_id": task.claim_id,
        "status": task.status,
    }


def _task_snapshot(task: PlanTask) -> dict:
    """快照里的日期用 ISO 字符串：snapshot_json 是 JSON 列，存字符串最稳。"""
    return {
        "week_no": task.week_no,
        "day_no": task.day_no,
        "scheduled_date": task.scheduled_date.isoformat() if task.scheduled_date else None,
        "domain": task.domain,
        "title": task.title,
        "detail": task.detail,
        "metric_codes": list(task.metric_codes or []),
        "claim_id": task.claim_id,
        "status": task.status,
    }


# ---------------------------------------------------------------------------
# SPA 方案列表（只读聚合）
# ---------------------------------------------------------------------------
def list_plans(db: Session, *, org_id: str, limit: int = 200) -> list[dict[str, Any]]:
    """方案列表（创建时间倒序）：一次带出建议数/已核验数，避免前端逐条打详情。"""
    rows = db.execute(
        select(Plan, Customer)
        .join(Customer, Customer.id == Plan.customer_id)
        .where(Plan.org_id == org_id)
        .order_by(Plan.created_at.desc())
        .limit(limit)
    ).all()
    if not rows:
        return []
    plan_ids = [plan.id for plan, _customer in rows]
    stats = db.execute(
        select(Claim.plan_id, Claim.status).where(Claim.plan_id.in_(plan_ids))
    ).all()
    claim_count: dict[str, int] = {}
    verified_count: dict[str, int] = {}
    for plan_id, status in stats:
        claim_count[plan_id] = claim_count.get(plan_id, 0) + 1
        if status == CLAIM_VERIFIED:
            verified_count[plan_id] = verified_count.get(plan_id, 0) + 1
    items: list[dict[str, Any]] = []
    for plan, customer in rows:
        items.append({
            "id": plan.id,
            "customer_name": customer.name,
            "status": plan.status,
            "revision_id": plan.revision_id,
            "summary": plan.summary,
            "refused": bool(plan.refusal_reason),
            "refusal_reason": plan.refusal_reason,
            "approved_by": plan.approved_by,
            "approved_at": plan.approved_at.isoformat() if plan.approved_at else None,
            "claim_count": claim_count.get(plan.id, 0),
            "verified_claim_count": verified_count.get(plan.id, 0),
            "created_at": plan.created_at.isoformat() if plan.created_at else None,
        })
    return items