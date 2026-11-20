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
from app.models.domain import Org, User


def get_db(db: Session = Depends(get_session)) -> Session:
    return db


def get_demo_user(db: Session = Depends(get_db),
                  x_user_email: str | None = Header(default=None, alias="X-User-Email")) -> User:
    email = x_user_email or settings.demo_user_email
    user = db.scalar(select(User).where(User.email == email))
    if user is None:
        raise AppError(ErrorCode.NOT_FOUND, f"演示用户不存在: {email}", 404)
    return user


def get_org(user: User = Depends(get_demo_user)) -> Org:
    from app.core.db import SessionLocal

    db = SessionLocal()
    try:
        org = db.get(Org, user.org_id)
    finally:
        db.close()
    if org is None:  # pragma: no cover - bootstrap 保证存在
        raise AppError(ErrorCode.NOT_FOUND, "机构不存在", 404)
    return org


def get_org_id(user: User = Depends(get_demo_user)) -> str:
    return user.org_id
