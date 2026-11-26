"""启动引导：建表（SQLite 开发模式）+ 演示机构/用户 + 三角色演示身份 + 第二机构账号。

生产/PostgreSQL 走 Alembic：`alembic upgrade head`。
SQLite 开发模式为了「零依赖跑起来」，启动时 create_all，两者 schema 由同一份模型定义保证一致；
0003/0004 这类数据/约束迁移在 SQLite 下不会被 alembic 执行，所以这里补一个幂等的旧角色归一化。
"""
from __future__ import annotations

from sqlalchemy import inspect, select, text, update
from sqlalchemy.exc import IntegrityError

from app.core.auth import hash_password
from app.core.config import settings
from app.core.db import SessionLocal, engine
from app.core.roles import DEMO_ROLE_USERS, ROLE_ADMIN, ROLE_CONSULTANT
from app.models import Base, Org, User

# 演示用的第二机构：跨机构 404 可以现场用 curl/脚本演示（前端切换器仍只列 demo 机构三角色）。
DEMO_TENANT_B_SLUG = "demo-b"
DEMO_TENANT_B_NAME = "演示第二机构"
DEMO_TENANT_B_EMAIL = "tenantb-admin@example.com"


def ensure_schema() -> None:
    if settings.is_postgres:
        return
    Base.metadata.create_all(engine)
    # create_all 只建缺失表，不会给老 SQLite 表加列；这里幂等补 0005/0006 的列
    columns = {column["name"] for column in inspect(engine).get_columns("app_user")}
    with engine.begin() as conn:
        if "password_hash" not in columns:
            conn.execute(text("ALTER TABLE app_user ADD COLUMN password_hash VARCHAR(255)"))
        if "session_epoch" not in columns:
            conn.execute(
                text("ALTER TABLE app_user ADD COLUMN session_epoch INTEGER NOT NULL DEFAULT 0")
            )


def normalize_legacy_roles() -> None:
    """SQLite create_all 不会执行 alembic 0003；老库里的 health_manager 在这里归一化。"""
    with SessionLocal() as db:
        db.execute(
            update(User).where(User.role == "health_manager").values(role=ROLE_CONSULTANT)
        )
        db.commit()


def _ensure_user(db, org: Org, *, email: str, name: str, role: str) -> User:
    email = email.strip().lower()
    user = db.scalar(select(User).where(User.org_id == org.id, User.email == email))
    if user is None:
        user = User(org_id=org.id, email=email, name=name, role=role)
        db.add(user)
        db.flush()
    if user.password_hash is None:
        # 老库/首次 seed：补默认演示密码；已有 hash 不重置，避免覆盖用户改过的密码
        user.password_hash = hash_password(settings.demo_password)
    return user


def ensure_demo_identity() -> tuple[Org, User]:
    with SessionLocal() as db:
        org = db.scalar(select(Org).where(Org.slug == "demo"))
        if org is None:
            org = Org(name=settings.demo_org_name, slug="demo")
            db.add(org)
            db.flush()
        user = _ensure_user(
            db, org,
            email=settings.demo_user_email,
            name="演示健康管理师",
            role=ROLE_ADMIN,
        )
        db.commit()
        db.refresh(org)
        db.refresh(user)
        return org, user


def ensure_demo_roles() -> None:
    """幂等补齐咨询师/审核演示账号（admin 由 ensure_demo_identity 负责）。"""
    with SessionLocal() as db:
        org = db.scalar(select(Org).where(Org.slug == "demo"))
        if org is None:
            return  # ensure_demo_identity 必须先生效
        for role, email, name in DEMO_ROLE_USERS:
            _ensure_user(db, org, email=email, name=name, role=role)
        try:
            db.commit()
        except IntegrityError:  # 多 worker 并发启动：另一个进程已插入，回滚即可
            db.rollback()


def ensure_demo_tenant_b() -> None:
    """演示第二机构 + 管理员账号：用于现场演示「跨机构按 id 访问一律 404」。"""
    with SessionLocal() as db:
        org = db.scalar(select(Org).where(Org.slug == DEMO_TENANT_B_SLUG))
        if org is None:
            org = Org(name=DEMO_TENANT_B_NAME, slug=DEMO_TENANT_B_SLUG)
            db.add(org)
            db.flush()
        _ensure_user(
            db, org,
            email=DEMO_TENANT_B_EMAIL,
            name="演示第二机构管理员",
            role=ROLE_ADMIN,
        )
        try:
            db.commit()
        except IntegrityError:
            db.rollback()


def bootstrap_all() -> None:
    ensure_schema()
    normalize_legacy_roles()
    if settings.seed_demo:
        ensure_demo_identity()
        ensure_demo_roles()
        ensure_demo_tenant_b()
