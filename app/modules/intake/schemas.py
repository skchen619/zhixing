"""intake 模块的数据契约（pydantic v2）。

刻意分两层：
- Draft 层（BasicField / MetricItemDraft / ExtractionDraft）：抽取内核的产物，**永远不直接生效**，
  只能变成 draft/pending 记录；
- API 层（ReportCreateResponse / ReportDetail / ...）：对外 JSON 形状，字段名与 Draft 层保持一致，
  避免前端、评测脚本、下游模块各自写一套映射。

把 source_quote / page_no 设为必填而不是可选，是这套代码里最重要的一行设计：
没有引文就没有可溯源，宁可丢弃该指标也不能编一个出来。
"""
from __future__ import annotations

import datetime as dt
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

Gender = Literal["male", "female", "unknown"]
Judgment = Literal["normal", "high", "low", "unknown"]
ReviewStatus = Literal["pending", "adopted", "corrected"]
MetricAction = Literal["adopted", "corrected"]


# ---------------------------------------------------------------------------
# Draft 层：抽取内核
# ---------------------------------------------------------------------------
class BasicField(BaseModel):
    """报告首页的基础信息。缺失一律 None——不要用空字符串冒充「已识别」。"""

    model_config = ConfigDict(extra="ignore")

    name: str | None = None
    gender: Gender = "unknown"
    birth_date: dt.date | None = None
    report_date: dt.date | None = None
    phone_masked: str | None = None
    # 基础信息整体置信度：四个关键字段都识别到才会接近 1
    confidence: float = 0.0


class MetricItemDraft(BaseModel):
    """一条指标草稿。source_quote 必须逐字摘自报告原文，page_no 从 1 开始。"""

    model_config = ConfigDict(extra="ignore")

    metric_code: str
    name_cn: str = ""
    value_num: float | None = None
    unit: str = ""
    ref_low: float | None = None
    ref_high: float | None = None
    source_quote: str
    page_no: int = Field(ge=1)
    confidence: float = 0.0
    judgment: Judgment = "unknown"


class ExtractionDraft(BaseModel):
    """一次抽取的完整产物。trace_error 记录模型兜底失败的原因（降级但有据可查）。"""

    model_config = ConfigDict(extra="ignore")

    basic: BasicField = Field(default_factory=BasicField)
    metrics: list[MetricItemDraft] = Field(default_factory=list)
    doctor_notes: list[str] = Field(default_factory=list)
    # 本次是否真的调用了模型兜底；兜底失败时把原因写进 trace_error（降级但有据可查）
    llm_used: bool = False
    trace_error: str | None = None
    rules_hit: int = 0


# ---------------------------------------------------------------------------
# API 层：接口形状
# ---------------------------------------------------------------------------
class StageProgress(BaseModel):
    name: str
    seq: int = 0
    status: str
    attempts: int = 0
    error_code: str | None = None
    checkpoint: dict[str, Any] = Field(default_factory=dict)


class JobProgress(BaseModel):
    """job/stage 进度。前端据此显示「解析中 2/3」，也是断点续跑的可视化。"""

    id: str
    kind: str
    status: str
    error_code: str | None = None
    progress: float = 0.0
    stages: list[StageProgress] = Field(default_factory=list)


class ReportCreateResponse(BaseModel):
    report_id: str
    customer_id: str
    job_id: str | None = None
    status: str
    # created=False 表示命中幂等：同一份文件之前已经传过，返回旧报告
    created: bool = True
    job: JobProgress | None = None


class RevisionInfo(BaseModel):
    id: str
    rev_no: int
    status: str
    created_by: str | None = None
    confirmed_by: str | None = None
    confirmed_at: dt.datetime | None = None
    extractor_version: str = ""
    metric_count: int = 0
    is_effective: bool = False


class MetricOut(BaseModel):
    metric_code: str
    name_cn: str = ""
    value_num: float | None = None
    unit: str = ""
    ref_low: float | None = None
    ref_high: float | None = None
    judgment: str = "unknown"
    review_status: ReviewStatus | str = "pending"
    confidence: float = 0.0
    source_quote: str | None = None
    page_no: int | None = None
    row_version: int = 1
    reviewed_by: str | None = None


class DoctorNoteOut(BaseModel):
    text: str
    page_no: int | None = None
    confirmed: bool = False


class RevisionDetail(RevisionInfo):
    basic: BasicField = Field(default_factory=BasicField)
    metrics: list[MetricOut] = Field(default_factory=list)
    doctor_notes: list[DoctorNoteOut] = Field(default_factory=list)


class ReportInfo(BaseModel):
    id: str
    customer_id: str
    customer_name: str = ""
    status: str
    report_date: dt.date | None = None
    source_system: str = "upload"
    file_sha256: str = ""
    page_count: int | None = None
    effective_revision_id: str | None = None
    error_code: str | None = None
    received_at: dt.datetime | None = None


class ReportDetail(BaseModel):
    report: ReportInfo
    revisions: list[RevisionInfo] = Field(default_factory=list)
    current_revision: RevisionDetail | None = None
    job: JobProgress | None = None


class BasicConfirmRequest(BaseModel):
    """门禁1：确认/修正基础信息。None 表示该字段不修改（patch 语义）。"""

    name: str | None = None
    gender: Gender | None = None
    birth_date: dt.date | None = None
    report_date: dt.date | None = None
    phone_masked: str | None = None
    revision_id: str | None = None


class MetricReviewItem(BaseModel):
    """门禁2的单条动作：adopted=采纳 AI 值；corrected=人工改成新值。"""

    metric_code: str
    action: MetricAction
    value_num: float | None = None
    # 乐观锁：客户端上次读到的 row_version，服务端不一致就 409
    row_version: int | None = None
    note: str | None = None


class MetricReviewRequest(BaseModel):
    items: list[MetricReviewItem]
    revision_id: str | None = None


__all__ = [
    "BasicField",
    "MetricItemDraft",
    "ExtractionDraft",
    "StageProgress",
    "JobProgress",
    "ReportCreateResponse",
    "RevisionInfo",
    "MetricOut",
    "DoctorNoteOut",
    "RevisionDetail",
    "ReportInfo",
    "ReportDetail",
    "BasicConfirmRequest",
    "MetricReviewItem",
    "MetricReviewRequest",
]
