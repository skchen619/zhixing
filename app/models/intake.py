"""体检报告接入：报告 → 修订（rN）→ 指标值 / 医生结论。

核心规则：AI 产出的记录一律 draft，只有带 confirmed_by 的修订才能被下游引用。
"""
from __future__ import annotations

import datetime as dt

import sqlalchemy as sa
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.ids import new_id
from app.models.base import Base, TimestampMixin

# 报告状态机
REPORT_UPLOADED = "uploaded"
REPORT_PARSING = "parsing"
REPORT_EXTRACTED = "extracted"
REPORT_REVIEWING = "reviewing"
REPORT_EFFECTIVE = "effective"
REPORT_FAILED = "failed"

# 修订状态
REV_DRAFT = "draft"
REV_CONFIRMED = "confirmed"
REV_EFFECTIVE = "effective"
REV_SUPERSEDED = "superseded"


class ExamReport(Base, TimestampMixin):
    __tablename__ = "exam_report"

    id: Mapped[str] = mapped_column(sa.String(40), primary_key=True, default=lambda: new_id("rep"))
    org_id: Mapped[str] = mapped_column(sa.ForeignKey("org.id", ondelete="CASCADE"), index=True, nullable=False)
    customer_id: Mapped[str] = mapped_column(
        sa.ForeignKey("customer.id", ondelete="CASCADE"), index=True, nullable=False
    )
    status: Mapped[str] = mapped_column(sa.String(30), nullable=False, default=REPORT_UPLOADED)
    file_key: Mapped[str] = mapped_column(sa.String(255), nullable=False)
    file_sha256: Mapped[str] = mapped_column(sa.String(64), nullable=False, index=True)
    report_date: Mapped[dt.date | None] = mapped_column(sa.Date, nullable=True)
    source_system: Mapped[str] = mapped_column(sa.String(40), nullable=False, default="upload")
    external_id: Mapped[str | None] = mapped_column(sa.String(80), nullable=True)
    batch_id: Mapped[str | None] = mapped_column(sa.String(60), nullable=True, index=True)
    received_at: Mapped[dt.datetime] = mapped_column(sa.DateTime(timezone=True), nullable=False)
    page_count: Mapped[int | None] = mapped_column(sa.Integer, nullable=True)
    raw_text_key: Mapped[str | None] = mapped_column(sa.String(255), nullable=True)
    effective_revision_id: Mapped[str | None] = mapped_column(sa.String(40), nullable=True)
    error_code: Mapped[str | None] = mapped_column(sa.String(60), nullable=True)

    revisions: Mapped[list["ExamRevision"]] = relationship(
        back_populates="report", cascade="all, delete-orphan", order_by="ExamRevision.rev_no"
    )

    __table_args__ = (
        sa.UniqueConstraint("org_id", "file_sha256", name="uq_report_file_sha"),
        sa.Index("ix_report_customer_date", "customer_id", "report_date"),
    )


class ExamRevision(Base, TimestampMixin):
    __tablename__ = "exam_revision"

    id: Mapped[str] = mapped_column(sa.String(40), primary_key=True, default=lambda: new_id("rev"))
    report_id: Mapped[str] = mapped_column(
        sa.ForeignKey("exam_report.id", ondelete="CASCADE"), index=True, nullable=False
    )
    rev_no: Mapped[int] = mapped_column(sa.Integer, nullable=False, default=1)
    status: Mapped[str] = mapped_column(sa.String(20), nullable=False, default=REV_DRAFT)
    created_by: Mapped[str | None] = mapped_column(sa.String(40), nullable=True)
    confirmed_by: Mapped[str | None] = mapped_column(sa.String(40), nullable=True)
    confirmed_at: Mapped[dt.datetime | None] = mapped_column(sa.DateTime(timezone=True), nullable=True)
    snapshot_json: Mapped[dict | None] = mapped_column(sa.JSON, nullable=True)
    extractor_version: Mapped[str] = mapped_column(sa.String(40), nullable=False, default="rule-v1")
    note: Mapped[str | None] = mapped_column(sa.Text, nullable=True)

    report: Mapped[ExamReport] = relationship(back_populates="revisions")
    metrics: Mapped[list["MetricValue"]] = relationship(
        back_populates="revision", cascade="all, delete-orphan", order_by="MetricValue.metric_code"
    )
    doctor_notes: Mapped[list["DoctorNote"]] = relationship(
        back_populates="revision", cascade="all, delete-orphan"
    )

    __table_args__ = (sa.UniqueConstraint("report_id", "rev_no", name="uq_revision_no"),)


class MetricValue(Base, TimestampMixin):
    """一条指标值。source_quote/page_no/confidence 是「可溯源」的地基，别省。"""

    __tablename__ = "metric_value"

    id: Mapped[str] = mapped_column(sa.String(40), primary_key=True, default=lambda: new_id("mrv"))
    revision_id: Mapped[str] = mapped_column(
        sa.ForeignKey("exam_revision.id", ondelete="CASCADE"), index=True, nullable=False
    )
    metric_code: Mapped[str] = mapped_column(sa.String(40), nullable=False)
    name_cn: Mapped[str] = mapped_column(sa.String(60), nullable=False, default="")
    value_num: Mapped[float | None] = mapped_column(sa.Float, nullable=True)
    value_text: Mapped[str | None] = mapped_column(sa.String(60), nullable=True)
    unit: Mapped[str] = mapped_column(sa.String(30), nullable=False, default="")
    ref_low: Mapped[float | None] = mapped_column(sa.Float, nullable=True)
    ref_high: Mapped[float | None] = mapped_column(sa.Float, nullable=True)
    judgment: Mapped[str] = mapped_column(sa.String(20), nullable=False, default="unknown")  # normal/high/low/unknown
    source_quote: Mapped[str | None] = mapped_column(sa.Text, nullable=True)
    page_no: Mapped[int | None] = mapped_column(sa.Integer, nullable=True)
    confidence: Mapped[float] = mapped_column(sa.Float, nullable=False, default=0.0)
    review_status: Mapped[str] = mapped_column(sa.String(20), nullable=False, default="pending")  # pending/adopted/corrected
    reviewed_by: Mapped[str | None] = mapped_column(sa.String(40), nullable=True)

    # 并发编辑保护：客户端提交 version，服务端不等则拒绝（乐观锁）
    row_version: Mapped[int] = mapped_column(sa.Integer, nullable=False, default=1)

    revision: Mapped[ExamRevision] = relationship(back_populates="metrics")

    __table_args__ = (
        sa.UniqueConstraint("revision_id", "metric_code", name="uq_metric_per_revision"),
        sa.Index("ix_metric_revision_judgment", "revision_id", "judgment"),
    )


class DoctorNote(Base, TimestampMixin):
    """原机构医生的结论原文——AI 不得改写，只做抽取 + 人工确认。"""

    __tablename__ = "doctor_note"

    id: Mapped[str] = mapped_column(sa.String(40), primary_key=True, default=lambda: new_id("dnt"))
    revision_id: Mapped[str] = mapped_column(
        sa.ForeignKey("exam_revision.id", ondelete="CASCADE"), index=True, nullable=False
    )
    text: Mapped[str] = mapped_column(sa.Text, nullable=False)
    page_no: Mapped[int | None] = mapped_column(sa.Integer, nullable=True)
    confirmed: Mapped[bool] = mapped_column(sa.Boolean, nullable=False, default=False)

    revision: Mapped[ExamRevision] = relationship(back_populates="doctor_notes")
