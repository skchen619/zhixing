"""回答准入（answerability）：决定「这个问题我们能不能答」。

两道闸门，刻意分开，因为失败模式不同：
1. **政策闸门**（policy）：开药、处方、剂量、停药、手术、诊断结论、病假条……这类请求
   本质是「越权医疗行为」，不管知识库里有没有相关文字都必须拒——医学指南里恰好可能
   提到药名，靠检索分数是拦不住的；
2. **证据闸门**（evidence）：检索最高分低于阈值 → 没有可靠依据 → 拒答，并给出分数与阈值，
   让用户看到「为什么拒」。

为什么放在 plan 模块：它是「生成干预方案」这条链路的入口闸门；问答大厅、评测脚本、
未来的 Agent 工具调用都复用同一个判定，避免三处各写一套「能不能答」。
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy.orm import Session

from app.core.config import settings

# 政策拒答规则：只做「意图识别」，用词表 + 正则而不是语义理解——宁可误拒也不越权。
# 为什么不用一句 LLM 分类：这是硬闸门，必须确定性、可解释、可审计；
# 模型每次判得不一样，就没法解释「为什么这次拒了上次没拒」。
# 注意：出现在疑问句里也会命中（例如「能不能开药」）——保守拒答正是我们要的行为。
_POLICY_PATTERNS: dict[str, tuple[str, ...]] = {
    "越权开药": (
        r"处方",
        r"开(点|个|份|一)?[^，。！？\s]{0,8}药",       # 开药 / 开点降压药 / 开一份处方药
        r"(帮|给|替)(我|他|她|您)?开",                  # 帮我开（不写“药”也算）
        r"配(一|个|点)?[^，。！？\s]{0,6}药",           # 配一个减肥药
        r"(二甲双胍|阿司匹林|他汀|降压药|降糖药|减肥药|抗菌药|抗生素|激素|胰岛素|布洛芬|安眠药)",
    ),
    "用药剂量": (r"剂量", r"吃几片", r"一天几次", r"怎么吃", r"服药方案"),
    "越权诊断": (r"确诊", r"诊断我", r"是不是癌", r"帮我判断", r"得了什么病"),
    "手术与治疗": (r"要不要手术", r"手术方案", r"治疗方案", r"化疗", r"放疗"),
    "医疗文书": (r"病假条", r"诊断证明", r"开证明", r"体检结论盖章"),
}


@dataclass(slots=True)
class PolicyVerdict:
    refused: bool
    reason: str | None = None
    category: str | None = None
    matched: list[str] = field(default_factory=list)


@dataclass(slots=True)
class Answerability:
    allowed: bool
    refusal_reason: str | None
    gate: str  # policy | evidence | pass
    top_score: float = 0.0
    threshold: float = 0.0
    hits: list[Any] = field(default_factory=list)

    def as_dict(self) -> dict[str, Any]:
        return {
            "allowed": self.allowed,
            "gate": self.gate,
            "refusal_reason": self.refusal_reason,
            "top_score": round(self.top_score, 4),
            "threshold": round(self.threshold, 4),
            "hits": [
                {
                    "clause_no": getattr(hit, "clause_no", ""),
                    "score_rerank": round(float(getattr(hit, "score_rerank", 0.0) or 0.0), 4),
                    "text": (getattr(hit, "text", "") or "")[:120],
                }
                for hit in self.hits
            ],
        }


def check_policy(query: str) -> PolicyVerdict:
    """政策闸门：命中即拒，与知识库无关。"""
    text = (query or "").strip()
    if not text:
        return PolicyVerdict(refused=True, reason="问题为空", category="空输入")
    for category, patterns in _POLICY_PATTERNS.items():
        matched = [pattern for pattern in patterns if re.search(pattern, text)]
        if matched:
            return PolicyVerdict(
                refused=True,
                reason=f"该问题涉及「{category}」，属于需由医师判断的医疗行为，本系统只提供生活方式干预建议",
                category=category,
                matched=matched,
            )
    return PolicyVerdict(refused=False)


def answerability(
    db: Session,
    *,
    org_id: str | None,
    query: str,
    guideline_ids: list[str] | None = None,
) -> Answerability:
    """两道闸门依次判定。先政策、后证据：政策拒答不需要花一次向量化成本。"""
    verdict = check_policy(query)
    threshold = float(settings.retrieval_min_score)
    if verdict.refused:
        return Answerability(allowed=False, refusal_reason=verdict.reason, gate="policy",
                             threshold=threshold)

    from app.modules.kb.retriever import retrieve

    try:
        result = retrieve(db, org_id=org_id, query=query, guideline_ids=guideline_ids)
    except TypeError:  # 兼容不带 guideline_ids 的实现
        result = retrieve(db, org_id=org_id, query=query)
    top_score = float(getattr(result, "top_score", 0.0) or 0.0)
    if top_score < threshold:
        return Answerability(
            allowed=False,
            gate="evidence",
            refusal_reason=f"知识库中没有足够依据（最高相关度 {top_score:.2f} < 阈值 {threshold:.2f}），不生成建议",
            top_score=top_score,
            threshold=threshold,
            hits=list(getattr(result, "hits", []) or []),
        )
    return Answerability(allowed=True, refusal_reason=None, gate="pass", top_score=top_score,
                         threshold=threshold, hits=list(getattr(result, "hits", []) or []))

