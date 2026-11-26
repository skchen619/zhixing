"""add app_user.password_hash

Revision ID: 0005_user_password_hash
Revises: 0004_guideline_org_unique
"""
from __future__ import annotations

import sqlalchemy as sa

from alembic import op

revision: str = "0005_user_password_hash"
down_revision: str | None = "0004_guideline_org_unique"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("app_user", sa.Column("password_hash", sa.String(length=255), nullable=True))


def downgrade() -> None:
    op.drop_column("app_user", "password_hash")
