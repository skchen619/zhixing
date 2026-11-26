"""add app_user.session_epoch

Revision ID: 0006_user_session_epoch
Revises: 0005_user_password_hash
"""
from __future__ import annotations

import sqlalchemy as sa

from alembic import op

revision: str = "0006_user_session_epoch"
down_revision: str | None = "0005_user_password_hash"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "app_user",
        sa.Column("session_epoch", sa.Integer(), nullable=False, server_default="0"),
    )


def downgrade() -> None:
    op.drop_column("app_user", "session_epoch")
