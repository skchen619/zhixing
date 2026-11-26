"""FastAPI 依赖：数据库会话、当前登录用户、机构上下文。

AUTH_MODE=session（默认）：只认 HttpOnly 会话 Cookie；未登录 401。
AUTH_MODE=demo：保留 X-User-Email 演示身份，仅供离线测试/本地演示，不是安全边界。
"""
from __future__ import annotations

from fastapi import Depends, Header, Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.auth import COOKIE_NAME, read_session_token
from app.core.config import settings
from app.core.db import get_session
from app.core.errors import AppError, ErrorCode
from app.core.roles import ALL_ROLES
from app.models.domain import User


def get_db(db: Session = Depends(get_session)) -> Session:
    return db


def _active_user(db: Session, user: User) -> User:
    if not user.is_active:
        # 停用与不存在分开：停用是「这个身份被禁用」，不是「查无此人」，便于前端给准确提示。
        raise AppError(ErrorCode.PERMISSION_DENIED, f"账号已停用: {user.email}", 403)
    return user


def get_current_user(
    request: Request,
    db: Session = Depends(get_db),
    x_user_email: str | None = Header(default=None, alias="X-User-Email"),
) -> User:
    if settings.auth_mode == "demo":
        email = x_user_email or settings.demo_user_email
        user = db.scalar(select(User).where(User.email == email))
        if user is None:
            raise AppError(ErrorCode.NOT_FOUND, f"演示用户不存在: {email}", 404)
        return _active_user(db, user)

    uid = read_session_token(request.cookies.get(COOKIE_NAME))
    if uid is None:
        raise AppError(ErrorCode.UNAUTHORIZED, "请先登录", 401)
    user = db.get(User, uid.uid)
    if user is None or user.session_epoch != uid.epoch:
        raise AppError(ErrorCode.UNAUTHORIZED, "会话已失效，请重新登录", 401)
    return _active_user(db, user)


# 兼容旧代码/测试的导入名；新代码用 get_current_user。
get_demo_user = get_current_user


def require_role(*roles: str):
    """岗位依赖工厂：角色不在允许集合内返回 403，不进入路由函数（也就不会泄露对象是否存在）。"""
    allowed = set(roles)
    unknown = allowed - set(ALL_ROLES)
    if unknown:  # pragma: no cover - 代码写错时尽早炸，避免「空集合 = 人人可进」
        raise ValueError(f"未知角色: {sorted(unknown)}")

    def _dependency(user: User = Depends(get_current_user)) -> User:
        if user.role not in allowed:
            raise AppError(ErrorCode.PERMISSION_DENIED, "当前身份无权限执行该操作", 403)
        return user

    return _dependency


def get_org_id(user: User = Depends(get_current_user)) -> str:
    return user.org_id
