"""FastAPI 依赖：数据库会话、演示身份、机构上下文。

骨架期刻意不做真实登录：演示 org/user 由启动时的 bootstrap 保证存在，
接口通过 X-User-Email 头可切换演示用户。真实登录（OAuth2/SSO）留了接入点。
"""
from __future__ import annotations

from fastapi import Depends, Header
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.db import get_session
from app.core.errors import AppError, ErrorCode
from app.core.roles import ALL_ROLES
from app.models.domain import User


def get_db(db: Session = Depends(get_session)) -> Session:
    return db


def get_demo_user(db: Session = Depends(get_db),
                  x_user_email: str | None = Header(default=None, alias="X-User-Email")) -> User:
    email = x_user_email or settings.demo_user_email
    user = db.scalar(select(User).where(User.email == email))
    if user is None:
        raise AppError(ErrorCode.NOT_FOUND, f"演示用户不存在: {email}", 404)
    if not user.is_active:
        # 停用与不存在分开：停用是「这个身份被禁用」，不是「查无此人」，便于前端给准确提示。
        raise AppError(ErrorCode.PERMISSION_DENIED, f"账号已停用: {email}", 403)
    return user


def require_role(*roles: str):
    """岗位依赖工厂：角色不在允许集合内返回 403，不进入路由函数（也就不会泄露对象是否存在）。"""
    allowed = set(roles)
    unknown = allowed - set(ALL_ROLES)
    if unknown:  # pragma: no cover - 代码写错时尽早炸，避免「空集合 = 人人可进」
        raise ValueError(f"未知角色: {sorted(unknown)}")

    def _dependency(user: User = Depends(get_demo_user)) -> User:
        if user.role not in allowed:
            raise AppError(ErrorCode.PERMISSION_DENIED, "当前身份无权限执行该操作", 403)
        return user

    return _dependency


def get_org_id(user: User = Depends(get_demo_user)) -> str:
    return user.org_id
