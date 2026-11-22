"""方案生成：生效修订 → 检索指南 → 结构化 claims → 引用校验 → 28 天任务。

核心取舍：**先检索、后生成**。把检索到的条款（带真实 chunk_id）放进 prompt，模型只能「选择引用」
而不能凭空编造；再用服务端 citation 校验兜底。检索分低于阈值时连模型都不调，直接拒答——
这样既省钱，也避免模型在「没证据」的情况下自由发挥。

拒答分支产出的是 Plan(status=draft, refusal_reason=...)，不是异常：
拒答是产品正确行为（并且写进 snapshot 便于评测「拒答正确率」），转成 500 反而给前端添乱。
"""
from __future__ import annotations

import datetime as dt

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.errors import AppError, ErrorCode
from app.core.trace import record_trace, trace_error
from app.llm.base import StructuredOutputError
from app.llm.registry import get_llm
from app.models.base import utcnow
from app.models.intake import REV_EFFECTIVE, ExamRevision
from app.models.plan import (
    CLAIM_NEEDS_HUMAN,
    CLAIM_REJECTED,
    CLAIM_VERIFIED,
    PLAN_APPROVED,
    PLAN_DRAFT,
    Claim,
    Plan,
    PlanTask,
)
from app.modules.kb.citation import validate_claims
from app.modules.kb.retriever import retrieve
from app.modules.kb.schemas import ClaimDraft
from app.modules.plan.schemas import PlanDraftSchema

_JUDGMENT_CN = {"high": "偏高", "low": "偏低", "unknown": "异常"}
_VALID_DOMAINS = ("diet", "exercise", "sleep", "monitor")
# 28 天任务按四个域轮转，保证「吃、动、睡、测」都被覆盖，而不是 28 条饮食建议
_TASK_DOMAINS = ("diet", "exercise", "sleep", "monitor")

# 没有对应 claim 时的通用任务模板（有 claim 时标题从 claim 文本派生）
_GENERIC_TASKS: dict[str, tuple[str, str]] = {
    "diet": ("每日饮食记录：控制精制碳水与添加糖", "记录三餐主食与含糖饮料，主食粗细搭配，保证蔬菜摄入。"),
    "exercise": ("有氧运动 30 分钟：快走/慢跑/骑车", "中等强度即可（微喘但能说话），每周累计 150 分钟。"),
    "sleep": ("固定作息：23 点前入睡，保证 7 小时睡眠", "睡前 1 小时不看屏幕，减少咖啡因与酒精。"),
    "monitor": ("每周监测体重、腰围与血压并记录", "同一时间、同样条件测量，异常波动及时联系健康管理师。"),
}

_PROMPT_TEMPLATE = """你是体检后健康管理师。请基于下面【指南条款】为这位客户写一份 28 天生活方式干预方案。

客户本次异常指标：
{metrics}

检索到的指南条款（引用时只能从这些 chunk_id 里选，不得编造）：
{evidence}

硬性要求：
1. summary 用 2~3 句话概括本方案目标与复查建议；
2. 每条 claim 必须给出 evidence_chunk_ids（只能取上面列出的 chunk_id）；找不到对应依据时 evidence_chunk_ids 留空数组，系统会自动转人工补依据；
3. metric_refs 只能使用客户本次出现过的指标 code；
4. domain 只能取 diet / exercise / sleep / monitor 之一。
"""


def generate_plan(
    db: Session,
    *,
    org_id: str,
    revision_id: str,
    start_date: dt.date | None = None,
) -> Plan:
    """生成方案草稿。三条出口：无依据拒答 / 全部引用被拒的拒答 / 正常草稿。"""
    revision = _load_revision(db, org_id=org_id, revision_id=revision_id)
    # 幂等：同一份生效修订重复点「生成方案」不应重复调模型、也不应堆出多份互相矛盾的草稿。
    # 已有未作废方案（draft/approved）时直接返回它；想重生成需先退回旧方案。
    existing_plan = db.scalar(
        select(Plan)
        .where(
            Plan.revision_id == revision.id,
            Plan.status.in_([PLAN_DRAFT, PLAN_APPROVED]),
        )
        .order_by(Plan.created_at.desc())
    )
    if existing_plan is not None:
        return existing_plan
    start = start_date or dt.date.today()
    metrics = list(revision.metrics)
    abnormal = [metric for metric in metrics if (metric.judgment or "unknown") != "normal"]
    query = _build_query(abnormal)
    retrieval = retrieve(db, org_id=org_id, query=query)

    threshold = float(settings.retrieval_min_score)
    top_score = round(float(retrieval.top_score), 6)
    if top_score < threshold:
        return _persist_refusal(
            db,
            revision=revision,
            org_id=org_id,
            start=start,
            query=query,
            refusal_reason=f"NO_EVIDENCE: 检索最高分 {top_score:.2f} < 阈值 {threshold:.2f}",
            snapshot_extra={
                "retrieval_top_score": top_score,
                "retrieval_min_score": threshold,
                "retrieval_hits": _hit_snapshot(retrieval),
            },
        )

    # 只有检索到依据后才调模型：把候选条款原样放进 prompt，模型的任务是「选择引用」而不是自由发挥
    llm = get_llm()
    prompt = _PROMPT_TEMPLATE.format(
        metrics=_metrics_block(abnormal),
        evidence="\n".join(
            f"- chunk_id={hit.chunk_id} | 第{hit.clause_no}条 | {hit.heading_path} | {hit.text}"
            for hit in retrieval.hits
        ),
    )
    try:
        draft, llm_result = llm.chat_structured(user=prompt, schema=PlanDraftSchema)
    except StructuredOutputError as exc:
        trace_error(
            db,
            task_type="plan_generate",
            error_code=ErrorCode.MODEL_UNAVAILABLE,
            org_id=org_id,
            related_type="exam_revision",
            related_id=revision_id,
        )
        db.commit()
        raise AppError(
            ErrorCode.MODEL_UNAVAILABLE, "方案结构化生成失败：模型输出不是合法的结构化 JSON", 503
        ) from exc
    record_trace(
        db,
        llm_result,
        task_type="plan_generate",
        org_id=org_id,
        related_type="exam_revision",
        related_id=revision_id,
    )

    claims_in = [
        ClaimDraft(
            text=(claim.text or "").strip(),
            domain=_normalize_domain(claim.domain),
            metric_refs=list(claim.metric_refs),
            evidence_chunk_ids=list(claim.evidence_chunk_ids),
        )
        for claim in draft.claims
    ]
    metric_codes = {metric.metric_code for metric in metrics}
    validated = validate_claims(
        db, org_id=org_id, claims=claims_in, retrieval=retrieval, metric_codes=metric_codes
    )
    kept = [
        claim for claim in validated if claim.status in (CLAIM_VERIFIED, CLAIM_NEEDS_HUMAN)
    ]
    rejected = [claim for claim in validated if claim.status == CLAIM_REJECTED]

    if not kept:
        # 契约要求：全部被拒 → 拒答。模型确实生成了建议，但一条都没有真实依据，不能放行
        reasons = "、".join(sorted({claim.reject_reason or "UNKNOWN" for claim in rejected}))
        return _persist_refusal(
            db,
            revision=revision,
            org_id=org_id,
            start=start,
            query=query,
            refusal_reason=f"NO_EVIDENCE: 生成 {len(validated)} 条建议全部未通过引用校验（{reasons}）",
            snapshot_extra={
                "retrieval_top_score": top_score,
                "retrieval_hits": _hit_snapshot(retrieval),
                "rejected_claims": [_claim_snapshot(claim) for claim in rejected],
            },
        )

    plan = Plan(
        org_id=org_id,
        customer_id=revision.report.customer_id,
        revision_id=revision.id,
        guideline_ids=sorted({hit.guideline_id for hit in retrieval.hits}),
        status=PLAN_DRAFT,  # AI 产出永不直接生效：必须人工签发（门禁 4）
        start_date=start,
        summary=(draft.summary or "").strip() or None,
        prompt_version=settings.prompt_version,
    )
    plan.snapshot_json = {
        "query": query,
        "retrieval_top_score": top_score,
        "retrieval_hits": _hit_snapshot(retrieval),
        # 被拒的 claims 不落 claim 表（避免污染方案正文），但留在快照里，复盘/评测能看到模型错在哪
        "rejected_claims": [_claim_snapshot(claim) for claim in rejected],
        "generated_at": utcnow().isoformat(),
    }
    db.add(plan)
    db.flush()

    claim_rows: list[Claim] = []
    for seq, validated_claim in enumerate(kept):
        row = Claim(
            plan_id=plan.id,
            seq=seq,
            domain=validated_claim.domain,
            text=validated_claim.text,
            evidence_chunk_ids=validated_claim.evidence_chunk_ids,
            metric_refs=validated_claim.metric_refs,
            status=validated_claim.status,
            min_similarity=validated_claim.min_similarity,
            reject_reason=validated_claim.reject_reason,
        )
        db.add(row)
        claim_rows.append(row)
    db.flush()

    fallback_codes = sorted({metric.metric_code for metric in abnormal}) or sorted(metric_codes)
    _build_tasks(db, plan=plan, claims=claim_rows, start=start, fallback_metric_codes=fallback_codes)
    db.commit()
    return plan


# --------------------------------------------------------------------------- #
# 内部工具
# --------------------------------------------------------------------------- #
def _load_revision(db: Session, *, org_id: str, revision_id: str) -> ExamRevision:
    revision = db.get(ExamRevision, revision_id)
    report = revision.report if revision is not None else None
    if revision is None or report is None or report.org_id != org_id:
        # 跨机构不可见时也回 404（不泄露「这个 id 存在」）
        raise AppError(ErrorCode.NOT_FOUND, "检查修订不存在", 404)
    if revision.status != REV_EFFECTIVE:
        raise AppError(
            ErrorCode.INVALID_STATE,
            f"只有生效修订才能生成方案，当前修订状态为 {revision.status}",
            400,
        )
    return revision


def _build_query(abnormal_metrics) -> str:
    """把异常项拼成检索 query，再补「生活方式干预建议」把召回拉向干预类条款而不是诊断类条款。"""
    terms = [
        f"{(metric.name_cn or metric.metric_code)}{_JUDGMENT_CN.get(metric.judgment, '异常')}"
        for metric in abnormal_metrics
    ]
    if not terms:  # 本次没有异常项：仍可给通用生活方式建议，不能直接拒答
        terms = ["常规健康体检"]
    return " ".join(terms) + " 生活方式干预建议"


def _metrics_block(abnormal_metrics) -> str:
    if not abnormal_metrics:
        return "（本次报告无异常指标，请给出通用生活方式建议）"
    lines = []
    for metric in abnormal_metrics:
        value = "" if metric.value_num is None else f"{metric.value_num:g}"
        lines.append(
            f"- {metric.name_cn or metric.metric_code}（{metric.metric_code}）: "
            f"{value}{metric.unit or ''} {_JUDGMENT_CN.get(metric.judgment, '异常')}"
        )
    return "\n".join(lines)


def _normalize_domain(domain: str | None) -> str:
    """模型偶尔会输出「饮食」等中文域；统一落成模型字典里的英文枚举，未知归 general。"""
    cleaned = (domain or "").strip().lower()
    return cleaned if cleaned in _VALID_DOMAINS else "general"


def _build_tasks(
    db: Session,
    *,
    plan: Plan,
    claims: list[Claim],
    start: dt.date,
    fallback_metric_codes: list[str],
) -> None:
    """W1D1 ~ W4D7 共 28 条任务。标题优先从同域 claim 派生，保证任务和「有依据的建议」对得上。"""
    # 只有 verified 的建议才能驱动「28 天任务」的标题/依据；
    # needs_human（无依据待补）的 claim 不参与派生，任务退回通用模板，避免把无依据建议变成可执行任务
    claims_by_domain: dict[str, list[Claim]] = {}
    for claim in claims:
        if claim.status != CLAIM_VERIFIED:
            continue
        claims_by_domain.setdefault(claim.domain, []).append(claim)

    for index in range(28):
        week_no = index // 7 + 1
        day_no = index % 7 + 1
        domain = _TASK_DOMAINS[index % len(_TASK_DOMAINS)]
        pool = claims_by_domain.get(domain) or []
        claim = pool[(index // len(_TASK_DOMAINS)) % len(pool)] if pool else None

        if claim is not None:
            title = (claim.text or "").strip()[:60] or _GENERIC_TASKS[domain][0]
            evidence = "、".join(claim.evidence_chunk_ids or [])
            detail = f"依据：{claim.text}" + (f"（证据 {evidence}）" if evidence else "")
            metric_codes = list(claim.metric_refs or [])
        else:
            title, detail = _GENERIC_TASKS[domain]
            metric_codes = list(fallback_metric_codes)

        db.add(
            PlanTask(
                plan_id=plan.id,
                week_no=week_no,
                day_no=day_no,
                scheduled_date=start + dt.timedelta(days=index),
                domain=domain,
                title=title[:160],
                detail=detail,
                metric_codes=metric_codes,
                claim_id=claim.id if claim is not None else None,
                status="pending",
            )
        )


def _persist_refusal(
    db: Session,
    *,
    revision: ExamRevision,
    org_id: str,
    start: dt.date,
    query: str,
    refusal_reason: str,
    snapshot_extra: dict | None = None,
) -> Plan:
    """把拒答也落成 Plan：前端能展示「为什么没出方案」，评测能统计拒答正确率。"""
    plan = Plan(
        org_id=org_id,
        customer_id=revision.report.customer_id,
        revision_id=revision.id,
        status=PLAN_DRAFT,  # draft + refusal_reason：不可签发（approve 会拒绝），但保留可追溯
        start_date=start,
        summary=None,
        refusal_reason=refusal_reason,
        prompt_version=settings.prompt_version,
    )
    snapshot = {
        "refused": True,
        "refusal_code": ErrorCode.NO_EVIDENCE,
        "query": query,
        "generated_at": utcnow().isoformat(),
    }
    snapshot.update(snapshot_extra or {})
    plan.snapshot_json = snapshot
    db.add(plan)
    db.flush()
    db.commit()
    return plan


def _hit_snapshot(retrieval) -> list[dict]:
    return [
        {"chunk_id": hit.chunk_id, "clause_no": hit.clause_no, "score_rerank": hit.score_rerank}
        for hit in retrieval.hits
    ]


def _claim_snapshot(claim) -> dict:
    return {
        "text": claim.text,
        "domain": claim.domain,
        "metric_refs": list(claim.metric_refs or []),
        "evidence_chunk_ids": list(claim.evidence_chunk_ids or []),
        "status": claim.status,
        "reject_reason": claim.reject_reason,
    }
