"""知识层：指南 + 条款级分片。"""
from __future__ import annotations

import datetime as dt

import sqlalchemy as sa
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.config import settings
from app.core.ids import new_id
from app.models.base import Base, EmbeddingType, TimestampMixin


class Guideline(Base, TimestampMixin):
    """指南/规范。版本化是硬要求：已签发计划引用的是「哪一版」，不是「最新版」。"""

    __tablename__ = "guideline"

    id: Mapped[str] = mapped_column(sa.String(40), primary_key=True, default=lambda: new_id("gdl"))
    org_id: Mapped[str | None] = mapped_column(sa.ForeignKey("org.id", ondelete="CASCADE"), index=True, nullable=True)
    title: Mapped[str] = mapped_column(sa.String(200), nullable=False)
    publisher: Mapped[str] = mapped_column(sa.String(160), nullable=False, default="")
    version: Mapped[str] = mapped_column(sa.String(40), nullable=False, default="v1")
    effective_date: Mapped[dt.date | None] = mapped_column(sa.Date, nullable=True)
    status: Mapped[str] = mapped_column(sa.String(20), nullable=False, default="active")  # active/archived
    source_uri: Mapped[str | None] = mapped_column(sa.String(300), nullable=True)
    chunk_count: Mapped[int] = mapped_column(sa.Integer, nullable=False, default=0)

    chunks: Mapped[list["GuidelineChunk"]] = relationship(
        back_populates="guideline", cascade="all, delete-orphan", order_by="GuidelineChunk.seq"
    )

    __table_args__ = (
        sa.UniqueConstraint("org_id", "title", "version", name="uq_guideline_title_version"),
    )


class GuidelineChunk(Base, TimestampMixin):
    """按条款切分的片段：带 clause_no / heading_path / 字符区间，检索命中后能直接指回原文。"""

    __tablename__ = "guideline_chunk"

    id: Mapped[str] = mapped_column(sa.String(40), primary_key=True, default=lambda: new_id("chk"))
    guideline_id: Mapped[str] = mapped_column(
        sa.ForeignKey("guideline.id", ondelete="CASCADE"), index=True, nullable=False
    )
    seq: Mapped[int] = mapped_column(sa.Integer, nullable=False, default=0)
    clause_no: Mapped[str] = mapped_column(sa.String(40), nullable=False, default="")
    heading_path: Mapped[str] = mapped_column(sa.String(300), nullable=False, default="")
    text: Mapped[str] = mapped_column(sa.Text, nullable=False)
    char_start: Mapped[int] = mapped_column(sa.Integer, nullable=False, default=0)
    char_end: Mapped[int] = mapped_column(sa.Integer, nullable=False, default=0)
    token_count: Mapped[int] = mapped_column(sa.Integer, nullable=False, default=0)
    embedding: Mapped[list[float] | None] = mapped_column(EmbeddingType(settings.embedding_dim), nullable=True)

    guideline: Mapped[Guideline] = relationship(back_populates="chunks")

    __table_args__ = (sa.UniqueConstraint("guideline_id", "seq", name="uq_chunk_seq"),)
