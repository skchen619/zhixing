"""机构、用户、客户、指标字典、外部字段映射。"""
from __future__ import annotations

import datetime as dt

import sqlalchemy as sa
from sqlalchemy.orm import Mapped, mapped_column

from app.core.ids import new_id
from app.models.base import Base, TimestampMixin


class Org(Base, TimestampMixin):
    __tablename__ = "org"

    id: Mapped[str] = mapped_column(sa.String(40), primary_key=True, default=lambda: new_id("org"))
    name: Mapped[str] = mapped_column(sa.String(120), nullable=False)
    slug: Mapped[str] = mapped_column(sa.String(60), unique=True, nullable=False)


class User(Base, TimestampMixin):
    """机构内账号。角色：consultant（咨询师）/ reviewer（审核）/ admin（管理员）。

    岗位只决定「能不能做」；数据可见范围由各 service 的 org 隔离负责。
    """

    __tablename__ = "app_user"

    id: Mapped[str] = mapped_column(sa.String(40), primary_key=True, default=lambda: new_id("usr"))
    org_id: Mapped[str] = mapped_column(sa.ForeignKey("org.id", ondelete="CASCADE"), index=True, nullable=False)
    email: Mapped[str] = mapped_column(sa.String(160), nullable=False)
    name: Mapped[str] = mapped_column(sa.String(60), nullable=False)
    role: Mapped[str] = mapped_column(sa.String(30), nullable=False, default="consultant")
    is_active: Mapped[bool] = mapped_column(sa.Boolean, nullable=False, default=True)
    # scrypt 编码串；null = 老数据/纯演示账号，bootstrap 会补
    password_hash: Mapped[str | None] = mapped_column(sa.String(255), nullable=True)
    # 会话代际：退出登录/改密时 +1，旧 token 立即失效
    session_epoch: Mapped[int] = mapped_column(sa.Integer, nullable=False, default=0)

    __table_args__ = (sa.UniqueConstraint("org_id", "email", name="uq_user_org_email"),)


class Customer(Base, TimestampMixin):
    """客户档案。姓名/手机号不是主键——真实落地靠 (org, source_system, external_id) 对齐外部系统。"""

    __tablename__ = "customer"

    id: Mapped[str] = mapped_column(sa.String(40), primary_key=True, default=lambda: new_id("cus"))
    org_id: Mapped[str] = mapped_column(sa.ForeignKey("org.id", ondelete="CASCADE"), index=True, nullable=False)
    name: Mapped[str] = mapped_column(sa.String(60), nullable=False)
    gender: Mapped[str] = mapped_column(sa.String(10), nullable=False, default="unknown")  # male/female/unknown
    birth_date: Mapped[dt.date | None] = mapped_column(sa.Date, nullable=True)
    phone_masked: Mapped[str | None] = mapped_column(sa.String(30), nullable=True)
    external_id: Mapped[str | None] = mapped_column(sa.String(80), nullable=True)
    source_system: Mapped[str] = mapped_column(sa.String(40), nullable=False, default="manual")
    note: Mapped[str | None] = mapped_column(sa.Text, nullable=True)

    __table_args__ = (
        sa.UniqueConstraint("org_id", "source_system", "external_id", name="uq_customer_external"),
        sa.Index("ix_customer_org_name", "org_id", "name"),
    )


class MetricDict(Base, TimestampMixin):
    """指标字典 + 参考区间（管理员可配，改动要升 rule_version，避免已签发报告被悄悄改判）。"""

    __tablename__ = "metric_dict"

    code: Mapped[str] = mapped_column(sa.String(40), primary_key=True)
    name_cn: Mapped[str] = mapped_column(sa.String(60), nullable=False)
    unit: Mapped[str] = mapped_column(sa.String(30), nullable=False, default="")
    category: Mapped[str] = mapped_column(sa.String(30), nullable=False, default="other")
    ref_low: Mapped[float | None] = mapped_column(sa.Float, nullable=True)
    ref_high: Mapped[float | None] = mapped_column(sa.Float, nullable=True)
    rule_version: Mapped[str] = mapped_column(sa.String(20), nullable=False, default="v1")
    is_active: Mapped[bool] = mapped_column(sa.Boolean, nullable=False, default=True)
    display_order: Mapped[int] = mapped_column(sa.Integer, nullable=False, default=0)


class FieldMapping(Base, TimestampMixin):
    """外部系统字段名 → 内部 metric_code。真实机构叫 FBG / GLU / 空腹血糖 的都有，必须可配。"""

    __tablename__ = "field_mapping"

    id: Mapped[str] = mapped_column(sa.String(40), primary_key=True, default=lambda: new_id("fmp"))
    org_id: Mapped[str] = mapped_column(sa.ForeignKey("org.id", ondelete="CASCADE"), index=True, nullable=False)
    source_system: Mapped[str] = mapped_column(sa.String(40), nullable=False, default="manual")
    external_field: Mapped[str] = mapped_column(sa.String(80), nullable=False)
    metric_code: Mapped[str] = mapped_column(sa.ForeignKey("metric_dict.code", ondelete="CASCADE"), nullable=False)
    note: Mapped[str | None] = mapped_column(sa.String(200), nullable=True)

    __table_args__ = (
        sa.UniqueConstraint("org_id", "source_system", "external_field", name="uq_mapping_external"),
    )
