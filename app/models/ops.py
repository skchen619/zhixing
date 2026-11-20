"""运维与评测：job/stage（幂等 + 断点续跑）、模型调用 trace、审计日志、评测集。"""
from __future__ import annotations

import datetime as dt

import sqlalchemy as sa
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.ids import new_id
from app.models.base import Base, TimestampMixin

JOB_QUEUED = "queued"
JOB_RUNNING = "running"
JOB_SUCCEEDED = "succeeded"
JOB_FAILED = "failed"

STAGE_PENDING = "pending"
STAGE_RUNNING = "running"
STAGE_SUCCEEDED = "succeeded"
STAGE_FAILED = "failed"
STAGE_SKIPPED = "skipped"


class Job(Base, TimestampMixin):
    """业务长任务。idempotency_key 唯一索引 → 重复提交只返回同一个 job，不会重复计费。"""

    __tablename__ = "job"

    id: Mapped[str] = mapped_column(sa.String(40), primary_key=True, default=lambda: new_id("job"))
    org_id: Mapped[str] = mapped_column(sa.ForeignKey("org.id", ondelete="CASCADE"), index=True, nullable=False)
    kind: Mapped[str] = mapped_column(sa.String(40), nullable=False)  # report_parse / guideline_ingest / plan_generate
    status: Mapped[str] = mapped_column(sa.String(20), nullable=False, default=JOB_QUEUED)
    idempotency_key: Mapped[str | None] = mapped_column(sa.String(120), nullable=True, unique=True)
    payload_json: Mapped[dict | None] = mapped_column(sa.JSON, nullable=True)
    related_type: Mapped[str | None] = mapped_column(sa.String(40), nullable=True)
    related_id: Mapped[str | None] = mapped_column(sa.String(40), nullable=True)
    attempts: Mapped[int] = mapped_column(sa.Integer, nullable=False, default=0)
    error_code: Mapped[str | None] = mapped_column(sa.String(60), nullable=True)
    message: Mapped[str | None] = mapped_column(sa.Text, nullable=True)
    started_at: Mapped[dt.datetime | None] = mapped_column(sa.DateTime(timezone=True), nullable=True)
    finished_at: Mapped[dt.datetime | None] = mapped_column(sa.DateTime(timezone=True), nullable=True)

    stages: Mapped[list["JobStage"]] = relationship(
        back_populates="job", cascade="all, delete-orphan", order_by="JobStage.seq"
    )


class JobStage(Base, TimestampMixin):
    """阶段级状态 + checkpoint：失败重跑时跳过已成功的阶段（断点续跑的最小实现）。"""

    __tablename__ = "job_stage"

    id: Mapped[str] = mapped_column(sa.String(40), primary_key=True, default=lambda: new_id("stg"))
    job_id: Mapped[str] = mapped_column(sa.ForeignKey("job.id", ondelete="CASCADE"), index=True, nullable=False)
    name: Mapped[str] = mapped_column(sa.String(60), nullable=False)
    seq: Mapped[int] = mapped_column(sa.Integer, nullable=False, default=0)
    status: Mapped[str] = mapped_column(sa.String(20), nullable=False, default=STAGE_PENDING)
    checkpoint_json: Mapped[dict | None] = mapped_column(sa.JSON, nullable=True)
    attempts: Mapped[int] = mapped_column(sa.Integer, nullable=False, default=0)
    error_code: Mapped[str | None] = mapped_column(sa.String(60), nullable=True)
    started_at: Mapped[dt.datetime | None] = mapped_column(sa.DateTime(timezone=True), nullable=True)
    finished_at: Mapped[dt.datetime | None] = mapped_column(sa.DateTime(timezone=True), nullable=True)

    job: Mapped[Job] = relationship(back_populates="stages")

    __table_args__ = (sa.UniqueConstraint("job_id", "name", name="uq_stage_name"),)


class AiTrace(Base, TimestampMixin):
    """每次模型调用一行：成本/延迟看板和评测归因都靠它。"""

    __tablename__ = "ai_trace"

    id: Mapped[str] = mapped_column(sa.String(40), primary_key=True, default=lambda: new_id("trc"))
    org_id: Mapped[str | None] = mapped_column(sa.String(40), index=True, nullable=True)
    task_type: Mapped[str] = mapped_column(sa.String(40), nullable=False)
    provider: Mapped[str] = mapped_column(sa.String(30), nullable=False, default="fake")
    model: Mapped[str] = mapped_column(sa.String(60), nullable=False, default="")
    prompt_version: Mapped[str] = mapped_column(sa.String(20), nullable=False, default="v1")
    input_tokens: Mapped[int] = mapped_column(sa.Integer, nullable=False, default=0)
    output_tokens: Mapped[int] = mapped_column(sa.Integer, nullable=False, default=0)
    cost_cny: Mapped[float] = mapped_column(sa.Float, nullable=False, default=0.0)
    latency_ms: Mapped[int] = mapped_column(sa.Integer, nullable=False, default=0)
    status: Mapped[str] = mapped_column(sa.String(20), nullable=False, default="ok")
    error_code: Mapped[str | None] = mapped_column(sa.String(60), nullable=True)
    related_type: Mapped[str | None] = mapped_column(sa.String(40), nullable=True)
    related_id: Mapped[str | None] = mapped_column(sa.String(40), nullable=True)


class AuditLog(Base, TimestampMixin):
    """谁在什么时候改了什么（含修改前后）。合规链路的证据。"""

    __tablename__ = "audit_log"

    id: Mapped[str] = mapped_column(sa.String(40), primary_key=True, default=lambda: new_id("aud"))
    org_id: Mapped[str] = mapped_column(sa.String(40), index=True, nullable=False)
    actor_id: Mapped[str | None] = mapped_column(sa.String(40), nullable=True)
    action: Mapped[str] = mapped_column(sa.String(60), nullable=False)
    object_type: Mapped[str] = mapped_column(sa.String(40), nullable=False)
    object_id: Mapped[str] = mapped_column(sa.String(40), nullable=False, index=True)
    before_json: Mapped[dict | None] = mapped_column(sa.JSON, nullable=True)
    after_json: Mapped[dict | None] = mapped_column(sa.JSON, nullable=True)


class EvalCase(Base, TimestampMixin):
    """评测集：一条用例 = 一个输入 + 一份金标准。kind: extraction / qa / refusal。"""

    __tablename__ = "eval_case"

    id: Mapped[str] = mapped_column(sa.String(40), primary_key=True, default=lambda: new_id("evc"))
    name: Mapped[str] = mapped_column(sa.String(120), nullable=False, unique=True)
    kind: Mapped[str] = mapped_column(sa.String(20), nullable=False, default="extraction")
    payload_json: Mapped[dict | None] = mapped_column(sa.JSON, nullable=True)
    gold_json: Mapped[dict | None] = mapped_column(sa.JSON, nullable=True)
    tags: Mapped[list | None] = mapped_column(sa.JSON, nullable=True)


class EvalRun(Base, TimestampMixin):
    __tablename__ = "eval_run"

    id: Mapped[str] = mapped_column(sa.String(40), primary_key=True, default=lambda: new_id("evr"))
    name: Mapped[str] = mapped_column(sa.String(120), nullable=False)
    config_json: Mapped[dict | None] = mapped_column(sa.JSON, nullable=True)
    status: Mapped[str] = mapped_column(sa.String(20), nullable=False, default="running")
    case_total: Mapped[int] = mapped_column(sa.Integer, nullable=False, default=0)
    finished_at: Mapped[dt.datetime | None] = mapped_column(sa.DateTime(timezone=True), nullable=True)


class EvalResult(Base, TimestampMixin):
    """一行 = 一次 run 里某条用例的某个指标。长表结构便于做趋势与消融对比。"""

    __tablename__ = "eval_result"

    id: Mapped[str] = mapped_column(sa.String(40), primary_key=True, default=lambda: new_id("evs"))
    run_id: Mapped[str] = mapped_column(sa.ForeignKey("eval_run.id", ondelete="CASCADE"), index=True, nullable=False)
    case_id: Mapped[str | None] = mapped_column(sa.ForeignKey("eval_case.id", ondelete="SET NULL"), nullable=True)
    metric_name: Mapped[str] = mapped_column(sa.String(60), nullable=False)
    value: Mapped[float] = mapped_column(sa.Float, nullable=False, default=0.0)
    detail_json: Mapped[dict | None] = mapped_column(sa.JSON, nullable=True)

    __table_args__ = (sa.Index("ix_eval_result_run_metric", "run_id", "metric_name"),)

