"""plan 模块的数据契约。

PlanDraftSchema 是喂给 `llm.chat_structured` 的结构化输出 schema——它是「模型能写什么」的边界：
模型只能输出 summary + claims，claims 里只有 text/domain/metric_refs/evidence_chunk_ids，
没有 status 字段。也就是说模型无法自称「已校验」，校验结论只能由服务端 citation 模块写。
这是抗幻觉设计里很关键的一条：不要把裁决权交给模型。
"""
from __future__ import annotations

import datetime as dt

from pydantic import BaseModel, Field


class ClaimOut(BaseModel):
    """模型可输出的一条建议。evidence_chunk_ids 为空 = 模型自认没依据，服务端会转人工。"""

    text: str
    domain: str = "diet"
    metric_refs: list[str] = Field(default_factory=list)
    evidence_chunk_ids: list[str] = Field(default_factory=list)


class PlanDraftSchema(BaseModel):
    """生成阶段的顶层结构化输出。"""

    summary: str = ""
    claims: list[ClaimOut] = Field(default_factory=list)


class TaskOut(BaseModel):
    """28 天任务卡的对外形态。"""

    id: str
    week_no: int
    day_no: int
    scheduled_date: dt.date | None = None
    domain: str
    title: str
    detail: str | None = None
    metric_codes: list[str] = Field(default_factory=list)
    claim_id: str | None = None
    status: str


class ClaimDetail(BaseModel):
    """方案详情里的一条建议（含引用校验结论，前端据此标红/标黄）。"""

    id: str
    seq: int
    domain: str
    text: str
    metric_refs: list[str] = Field(default_factory=list)
    evidence_chunk_ids: list[str] = Field(default_factory=list)
    status: str
    min_similarity: float | None = None
    reject_reason: str | None = None


class PlanDetail(BaseModel):
    """方案详情。snapshot_json 在 draft 阶段是生成元数据（含被拒 claims），approve 后是冻结快照。"""

    id: str
    org_id: str
    customer_id: str
    revision_id: str
    status: str
    start_date: dt.date | None = None
    summary: str | None = None
    refusal_reason: str | None = None
    guideline_ids: list[str] = Field(default_factory=list)
    claims: list[ClaimDetail] = Field(default_factory=list)
    tasks: list[TaskOut] = Field(default_factory=list)
    snapshot_json: dict | None = None
    approved_by: str | None = None
    approved_at: dt.datetime | None = None
    created_at: dt.datetime | None = None
