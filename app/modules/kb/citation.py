"""引用校验：「每条建议必须挂真实依据」这条产品硬承诺的守门员。

校验顺序的取舍（为什么这么排）：
1. 没有 evidence → needs_human：不是失败，是转人工补依据，方案仍可被人补全后签发；
2. evidence id 不在本次召回集 → rejected：这是「幻觉引用」，最危险，必须直接砍掉，
   否则模型随便编一个 chunk_id 就能绕过引用校验，整个卖点就没了；
3. metric 不在生效修订 → rejected：建议针对客户本次根本没查的指标，属于张冠李戴；
4. 相似度低于阈值 → rejected：引用存在但证据太弱，等同没有依据；
5. 全过 → verified，并把 min_similarity 写回去，签发快照里能直接看到「每条依据有多强」。

校验结果通过返回值表达而不是抛异常：拒答/转人工都是正常业务结果，异常会逼上层写 try/catch，
反而容易把「该拒答」吞成「服务 500」。
"""
from __future__ import annotations

from sqlalchemy.orm import Session

from app.core.config import settings
from app.models.plan import CLAIM_NEEDS_HUMAN, CLAIM_REJECTED, CLAIM_VERIFIED
from app.modules.kb.schemas import ClaimDraft, Hit, RetrievalResult, ValidatedClaim

# 结构化拒绝原因：前端提示、评测统计、审计复盘都按 code 匹配，不靠中文文案
EVIDENCE_NOT_RETRIEVED = "EVIDENCE_NOT_RETRIEVED"
EVIDENCE_TOO_WEAK = "EVIDENCE_TOO_WEAK"
METRIC_NOT_IN_REVISION = "METRIC_NOT_IN_REVISION"
NO_EVIDENCE = "NO_EVIDENCE"


def validate_claims(
    db: Session,
    *,
    org_id: str | None,
    claims: list[ClaimDraft],
    retrieval: RetrievalResult,
    metric_codes: set[str],
) -> list[ValidatedClaim]:
    """逐条校验，返回与入参等长的结论列表。

    db/org_id 当前不参与判定（证据可见性已由 retrieval 的候选集保证），保留参数是为了后续
    加「跨机构引用拦截」「按机构配置阈值」时不用改对外签名。
    """
    hit_by_id: dict[str, Hit] = {hit.chunk_id: hit for hit in retrieval.hits}
    results: list[ValidatedClaim] = []

    for claim in claims:
        evidence_ids = list(dict.fromkeys(str(x) for x in claim.evidence_chunk_ids))
        status = CLAIM_VERIFIED
        reject_reason: str | None = None
        min_similarity: float | None = None

        if not evidence_ids:
            status = CLAIM_NEEDS_HUMAN
            reject_reason = NO_EVIDENCE
        else:
            cited_hits = [hit_by_id[eid] for eid in evidence_ids if eid in hit_by_id]
            missing_ids = [eid for eid in evidence_ids if eid not in hit_by_id]
            if cited_hits:
                min_similarity = min(
                    _hit_similarity(hit, used_rerank=retrieval.used_rerank) for hit in cited_hits
                )

            if missing_ids:
                status = CLAIM_REJECTED
                reject_reason = EVIDENCE_NOT_RETRIEVED
            elif any(code not in metric_codes for code in claim.metric_refs):
                status = CLAIM_REJECTED
                reject_reason = METRIC_NOT_IN_REVISION
            elif min_similarity is None or min_similarity < settings.citation_min_similarity:
                status = CLAIM_REJECTED
                reject_reason = EVIDENCE_TOO_WEAK

        results.append(
            ValidatedClaim(
                text=claim.text,
                domain=claim.domain,
                metric_refs=list(claim.metric_refs),
                evidence_chunk_ids=evidence_ids,
                status=status,
                min_similarity=None if min_similarity is None else round(min_similarity, 6),
                reject_reason=reject_reason,
            )
        )
    return results


def _hit_similarity(hit: Hit, *, used_rerank: bool) -> float:
    """证据强度。

    优先用 rerank 分：它是 0~1 的可解释相关度（词覆盖+标题+条款号）；未启用 rerank 时退回
    向量余弦并截断负值。两类分数语义不同，所以按检索管线状态二选一，不做加权平均。
    """
    if used_rerank:
        return float(hit.score_rerank)
    return max(float(hit.score_vector), 0.0)
