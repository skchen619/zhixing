"""干预方案与 28 天计划：每条建议 = 一条 claim，必须挂 evidence + metric 引用。"""
from __future__ import annotations

import datetime as dt

import sqlalchemy as sa
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.ids import new_id
from app.models.base import Base, TimestampMixin

PLAN_DRAFT = "draft"
PLAN_APPROVED = "approved"
PLAN_PUBLISHED = "published"
PLAN_SUPERSEDED = "superseded"

CLAIM_VERIFIED = "verified"
CLAIM_UNVERIFIED = "unverified"       # 有引用但证据弱
CLAIM_REJECTED = "rejected"           # 引用校验不通过，已丢弃
CLAIM_NEEDS_HUMAN = "needs_human"     # 无依据，交人工补充


class Plan(Base, TimestampMixin):
    __tablename__ = "plan"

    id: Mapped[str] = mapped_column(sa.String(40), primary_key=True, default=lambda: new_id("pln"))
    org_id: Mapped[str] = mapped_column(sa.ForeignKey("org.id", ondelete="CASCADE"), index=True, nullable=False)
    customer_id: Mapped[str] = mapped_column(
        sa.ForeignKey("customer.id", ondelete="CASCADE"), index=True, nullable=False
    )
    revision_id: Mapped[str] = mapped_column(sa.ForeignKey("exam_revision.id", ondelete="RESTRICT"), nullable=False)
    guideline_ids: Mapped[list | None] = mapped_column(sa.JSON, nullable=True)
    status: Mapped[str] = mapped_column(sa.String(20), nullable=False, default=PLAN_DRAFT)
    start_date: Mapped[dt.date | None] = mapped_column(sa.Date, nullable=True)
    summary: Mapped[str | None] = mapped_column(sa.Text, nullable=True)
    refusal_reason: Mapped[str | None] = mapped_column(sa.Text, nullable=True)
    snapshot_json: Mapped[dict | None] = mapped_column(sa.JSON, nullable=True)
    approved_by: Mapped[str | None] = mapped_column(sa.String(40), nullable=True)
    approved_at: Mapped[dt.datetime | None] = mapped_column(sa.DateTime(timezone=True), nullable=True)
    prompt_version: Mapped[str] = mapped_column(sa.String(20), nullable=False, default="v1")

    tasks: Mapped[list["PlanTask"]] = relationship(
        back_populates="plan", cascade="all, delete-orphan",
        order_by="(PlanTask.week_no, PlanTask.day_no)",
    )
    claims: Mapped[list["Claim"]] = relationship(back_populates="plan", cascade="all, delete-orphan")

    __table_args__ = (sa.Index("ix_plan_customer_status", "customer_id", "status"),)


class Claim(Base, TimestampMixin):
    """方案里的每一句话/每一条建议。引用校验结果落在 status 上，这是「抗幻觉」的可审计证据。"""

    __tablename__ = "claim"

    id: Mapped[str] = mapped_column(sa.String(40), primary_key=True, default=lambda: new_id("clm"))
    plan_id: Mapped[str] = mapped_column(sa.ForeignKey("plan.id", ondelete="CASCADE"), index=True, nullable=False)
    seq: Mapped[int] = mapped_column(sa.Integer, nullable=False, default=0)
    domain: Mapped[str] = mapped_column(sa.String(30), nullable=False, default="general")  # diet/exercise/sleep/monitor
    text: Mapped[str] = mapped_column(sa.Text, nullable=False)
    evidence_chunk_ids: Mapped[list | None] = mapped_column(sa.JSON, nullable=True)
    metric_refs: Mapped[list | None] = mapped_column(sa.JSON, nullable=True)
    status: Mapped[str] = mapped_column(sa.String(20), nullable=False, default=CLAIM_NEEDS_HUMAN)
    min_similarity: Mapped[float | None] = mapped_column(sa.Float, nullable=True)
    reject_reason: Mapped[str | None] = mapped_column(sa.String(120), nullable=True)

    plan: Mapped[Plan] = relationship(back_populates="claims")


class PlanTask(Base, TimestampMixin):
    """28 天任务卡：W1D1 ~ W4D7。计划冻结后不再跟随报告变化。"""

    __tablename__ = "plan_task"

    id: Mapped[str] = mapped_column(sa.String(40), primary_key=True, default=lambda: new_id("tsk"))
    plan_id: Mapped[str] = mapped_column(sa.ForeignKey("plan.id", ondelete="CASCADE"), index=True, nullable=False)
    week_no: Mapped[int] = mapped_column(sa.Integer, nullable=False)
    day_no: Mapped[int] = mapped_column(sa.Integer, nullable=False)
    scheduled_date: Mapped[dt.date | None] = mapped_column(sa.Date, nullable=True)
    domain: Mapped[str] = mapped_column(sa.String(30), nullable=False, default="diet")
    title: Mapped[str] = mapped_column(sa.String(160), nullable=False)
    detail: Mapped[str | None] = mapped_column(sa.Text, nullable=True)
    metric_codes: Mapped[list | None] = mapped_column(sa.JSON, nullable=True)
    claim_id: Mapped[str | None] = mapped_column(sa.ForeignKey("claim.id", ondelete="SET NULL"), nullable=True)
    status: Mapped[str] = mapped_column(sa.String(20), nullable=False, default="pending")

    plan: Mapped[Plan] = relationship(back_populates="tasks")

    __table_args__ = (
        sa.UniqueConstraint("plan_id", "week_no", "day_no", name="uq_task_slot"),
    )

PLAN_DAYS = 28
PLAN_CHECKIN_DONE = "done"
PLAN_CHECKIN_SKIPPED = "skipped"


class PlanCheckin(Base, TimestampMixin):
    """28 天任务的执行打卡：同任务同天唯一（幂等 upsert），只允许已签发方案。"""

    __tablename__ = "plan_checkin"

    id: Mapped[str] = mapped_column(sa.String(40), primary_key=True, default=lambda: new_id("chk"))
    org_id: Mapped[str] = mapped_column(sa.ForeignKey("org.id", ondelete="CASCADE"), index=True, nullable=False)
    plan_id: Mapped[str] = mapped_column(sa.ForeignKey("plan.id", ondelete="CASCADE"), index=True, nullable=False)
    task_id: Mapped[str] = mapped_column(sa.ForeignKey("plan_task.id", ondelete="CASCADE"), index=True, nullable=False)
    checkin_date: Mapped[dt.date] = mapped_column(sa.Date, nullable=False)
    status: Mapped[str] = mapped_column(sa.String(20), nullable=False, default=PLAN_CHECKIN_DONE)
    note: Mapped[str | None] = mapped_column(sa.Text, nullable=True)
    actor_id: Mapped[str | None] = mapped_column(sa.String(40), nullable=True)

    plan: Mapped["Plan"] = relationship()
    task: Mapped["PlanTask"] = relationship()

    __table_args__ = (
        sa.UniqueConstraint("plan_id", "task_id", "checkin_date", name="uq_checkin_slot"),
        sa.Index("ix_plan_checkin_plan_date", "plan_id", "checkin_date"),
    )