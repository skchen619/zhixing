"""角色矩阵：历史 health_manager 迁移为 consultant。

Revision ID: 0003_user_roles
Revises: 0002_plan_checkin

只改数据不改表结构。没有历史 health_manager 数据的库执行后无变化。
"""
from alembic import op

revision: str = "0003_user_roles"
down_revision: str | None = "0002_plan_checkin"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("UPDATE app_user SET role = 'consultant' WHERE role = 'health_manager'")


def downgrade() -> None:
    # 有损：分不清「迁移前的 health_manager」与「迁移后真实新增的 consultant」，只能整体回退。
    # 回滚生产库优先恢复备份；这里的反向只保证迁移链可降级、旧代码能继续读到默认角色。
    op.execute("UPDATE app_user SET role = 'health_manager' WHERE role = 'consultant'")
