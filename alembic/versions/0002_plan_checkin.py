"""0002：28 天计划打卡表（plan_checkin）。

为什么单独建表而不是塞 JSON：打卡需要按天查询、唯一约束防重复、按任务聚合统计；
JSON 里做这些既慢又容易写出并发重复行。

Revision ID: 0002_plan_checkin
Revises: 0001_initial
Create Date: 2026-11-24
"""
from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "0002_plan_checkin"
down_revision: str | None = "0001_initial"
branch_labels: Sequence[str] | None = None
depends_on: Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "plan_checkin",
        sa.Column("id", sa.String(length=40), nullable=False),
        sa.Column("org_id", sa.String(length=40), nullable=False),
        sa.Column("plan_id", sa.String(length=40), nullable=False),
        sa.Column("task_id", sa.String(length=40), nullable=False),
        sa.Column("checkin_date", sa.Date(), nullable=False),
        sa.Column("status", sa.String(length=20), nullable=False),
        sa.Column("note", sa.Text(), nullable=True),
        sa.Column("actor_id", sa.String(length=40), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["org_id"], ["org.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["plan_id"], ["plan.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["task_id"], ["plan_task.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("plan_id", "task_id", "checkin_date", name="uq_checkin_slot"),
    )
    op.create_index("ix_plan_checkin_org_id", "plan_checkin", ["org_id"])
    op.create_index("ix_plan_checkin_plan_id", "plan_checkin", ["plan_id"])
    op.create_index("ix_plan_checkin_task_id", "plan_checkin", ["task_id"])
    op.create_index("ix_plan_checkin_plan_date", "plan_checkin", ["plan_id", "checkin_date"])


def downgrade() -> None:
    op.drop_index("ix_plan_checkin_plan_date", table_name="plan_checkin")
    op.drop_index("ix_plan_checkin_task_id", table_name="plan_checkin")
    op.drop_index("ix_plan_checkin_plan_id", table_name="plan_checkin")
    op.drop_index("ix_plan_checkin_org_id", table_name="plan_checkin")
    op.drop_table("plan_checkin")
