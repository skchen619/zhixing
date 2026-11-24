"""机构内岗位角色常量。

角色只回答「这个身份能不能做这类动作」；「能看到哪些数据」由 service 层的 org 隔离负责。
两边边界不同：CLI/Celery 没有当前用户语义，岗位判定只放在 HTTP 入口。
"""
from __future__ import annotations

ROLE_ADMIN = "admin"
ROLE_CONSULTANT = "consultant"
ROLE_REVIEWER = "reviewer"

ALL_ROLES = (ROLE_ADMIN, ROLE_CONSULTANT, ROLE_REVIEWER)
ROLE_LABELS = {
    ROLE_ADMIN: "管理员",
    ROLE_CONSULTANT: "咨询师",
    ROLE_REVIEWER: "审核",
}

# 演示身份（仅 demo / 本机）：与 web/src/stores/session.ts 的 DEMO_IDENTITIES 保持一致。
# 改这里的 email 必须同步改前端常量，否则身份切换器会切到不存在的用户。
DEMO_ROLE_USERS = (
    (ROLE_CONSULTANT, "consultant@example.com", "演示咨询师"),
    (ROLE_REVIEWER, "reviewer@example.com", "演示审核员"),
)
