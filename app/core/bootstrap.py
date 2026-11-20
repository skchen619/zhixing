"""启动引导：建表（SQLite 开发模式）+ 演示机构/用户。

生产/PostgreSQL 走 Alembic：`alembic upgrade head`。
SQLite 开发模式为了「零依赖跑起来」，启动时 create_all，两者 schema 由同一份模型定义保证一致。
"""
from __future__ import annotations

from sqlalchemy import select

from app.core.config import settings
from app.core.db import SessionLocal, engine
from app.models import Base, Org, User


def ensure_schema() -> None:
    if settings.is_postgres:
        return
    Base.metadata.create_all(engine)


def ensure_demo_identity() -> tuple[Org, User]:
    with SessionLocal() as db:
        org = db.scalar(select(Org).where(Org.slug == "demo"))
        if org is None:
            org = Org(name=settings.demo_org_name, slug="demo")
            db.add(org)
            db.flush()
        user = db.scalar(select(User).where(User.email == settings.demo_user_email))
        if user is None:
            user = User(
                org_id=org.id,
                email=settings.demo_user_email,
                name="演示健康管理师",
                role="admin",
            )
            db.add(user)
            db.commit()
        else:
            db.commit()
        return org, user


def bootstrap_all() -> None:
    ensure_schema()
    ensure_demo_identity()
