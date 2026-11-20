"""kb 模块的数据契约（Pydantic）。

这些模型是「检索 → 引用校验 → 方案生成」链路的公共语言：
- ChunkDraft：切分产物，还没落库，所以不带 id；
- Hit / RetrievalResult：检索结果，把向量、BM25、RRF、rerank 四路分数都留在同一条上，
  面试演示时能直接解释「为什么这条排第一」；
- ClaimDraft / ValidatedClaim：模型生成的一条建议 → 引用校验后的结论，
  校验结论是返回值而不是异常，因为「拒答」是正常业务结果。
"""
from __future__ import annotations

from pydantic import BaseModel, Field


class ChunkDraft(BaseModel):
    """条款级分片草稿。seq 从 0 开始，clause_no 是给人看的「第几条」。"""

    seq: int = 0
    clause_no: str = ""
    heading_path: str = ""
    text: str
    char_start: int = 0
    char_end: int = 0
    token_count: int = 0


class Hit(BaseModel):
    """一条召回命中。四路分数分开存，调试台和评测都能单独看每一路的效果。"""

    chunk_id: str
    guideline_id: str
    clause_no: str = ""
    heading_path: str = ""
    text: str = ""
    score_vector: float = 0.0
    score_bm25: float = 0.0
    score_fused: float = 0.0
    score_rerank: float = 0.0


class RetrievalResult(BaseModel):
    """一次检索结果。没有候选时 hits 为空、top_score=0，**不抛异常**：

    上层（方案生成）要靠 top_score < 阈值 来走拒答分支，异常会把「该拒答」变成「服务报错」。
    """

    query: str = ""
    hits: list[Hit] = Field(default_factory=list)
    top_score: float = 0.0
    used_rerank: bool = False


class ClaimDraft(BaseModel):
    """模型生成的一条建议草稿。evidence_chunk_ids 必须来自本次检索结果。"""

    text: str
    domain: str = "general"
    metric_refs: list[str] = Field(default_factory=list)
    evidence_chunk_ids: list[str] = Field(default_factory=list)


class ValidatedClaim(BaseModel):
    """引用校验后的结论。status 只有 verified / needs_human / rejected 三种。"""

    text: str
    domain: str = "general"
    metric_refs: list[str] = Field(default_factory=list)
    evidence_chunk_ids: list[str] = Field(default_factory=list)
    status: str = "needs_human"
    min_similarity: float | None = None
    reject_reason: str | None = None
