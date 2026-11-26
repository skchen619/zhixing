"""指南唯一约束加 org：不同机构可以各自导入同名同版本指南。

Revision ID: 0004_guideline_org_unique
Revises: 0003_user_roles

0001 建的 uq_guideline_title_version 是全局 (title, version)，多租户下机构 B 导入
机构 A 已存在的同名同版本指南会被唯一约束挡住（或更糟：复用 A 的行）。
改成 (org_id, title, version)：公共指南 org_id 为 NULL，SQLite/PG 均允许 NULL 参与唯一约束。
"""
import sqlalchemy as sa

from alembic import op

revision: str = "0004_guideline_org_unique"
down_revision: str | None = "0003_user_roles"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("guideline") as batch:
        batch.drop_constraint("uq_guideline_title_version", type_="unique")
        batch.create_unique_constraint(
            "uq_guideline_title_version", ["org_id", "title", "version"]
        )


def downgrade() -> None:
    """有损降级的前置条件：库里不能存在跨机构同名同版本指南。

    0004 允许两家机构各存一份 (title, version)；0003 的全局唯一无法容纳。
    这里显式拒绝而不是静默删除业务数据：先合并/删除重复指南，或直接恢复备份。
    """
    duplicate = op.get_bind().execute(
        sa.text(
            "SELECT title, version, COUNT(*) AS c FROM guideline "
            "GROUP BY title, version HAVING c > 1 LIMIT 1"
        )
    ).first()
    if duplicate is not None:
        raise RuntimeError(
            "存在跨机构同名同版本指南"
            f"（title={duplicate[0]!r}, version={duplicate[1]!r}），"
            "无法回退到 0003 的全局唯一约束；请先合并/删除重复指南或恢复备份。"
        )
    with op.batch_alter_table("guideline") as batch:
        batch.drop_constraint("uq_guideline_title_version", type_="unique")
        batch.create_unique_constraint("uq_guideline_title_version", ["title", "version"])
