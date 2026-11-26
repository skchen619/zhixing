"""pytest 全局装置：在导入 app 之前把环境变量固定成「SQLite + fake 模型」，保证离线可跑。"""
from __future__ import annotations

import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

TEST_DB = ROOT / "var" / "test.db"
TEST_DB.parent.mkdir(parents=True, exist_ok=True)
for suffix in ("", "-wal", "-shm"):
    stale = Path(str(TEST_DB) + suffix)
    if stale.exists():
        stale.unlink()

os.environ["DATABASE_URL"] = "sqlite:///./var/test.db"
os.environ["LLM_PROVIDER"] = "fake"
os.environ["TASK_MODE"] = "inline"
os.environ["STORAGE_DIR"] = "./var/test-storage"
# .env 切到 s3 后不能让测试去打真实对象存储：测试永远用本地后端
os.environ["STORAGE_PROVIDER"] = "local"
# 本地 .env 可能为了演示关闭限流；测试必须固定开启，限额由用例 monkeypatch
os.environ["RATE_LIMIT_ENABLED"] = "true"
# 本地 .env 可能为演示改 APP_ENV / 开 HEALTH_TOKEN；测试固定 dev + docs 开 + 无 token
os.environ["APP_ENV"] = "dev"
os.environ["ENABLE_API_DOCS"] = "true"
os.environ["HEALTH_TOKEN"] = ""
# 现有 276 个测试用 X-User-Email 切演示身份；本地登录专项测试自己 monkeypatch 成 session
os.environ["AUTH_MODE"] = "demo"
os.environ["SESSION_SECRET"] = "test-session-secret-at-least-32-chars"
os.environ["DEMO_PASSWORD"] = "test-demo-password"

import pytest  # noqa: E402

from app.core.db import SessionLocal, engine  # noqa: E402
from app.models import Base  # noqa: E402


@pytest.fixture(autouse=True)
def _reset_rate_limiter():
    from app.core.rate_limit import reset_rate_limiter

    reset_rate_limiter()
    yield
    reset_rate_limiter()


@pytest.fixture(scope="session", autouse=True)
def _schema():
    Base.metadata.create_all(engine)
    from app.core.bootstrap import ensure_demo_identity, ensure_demo_roles, ensure_demo_tenant_b

    org, _user = ensure_demo_identity()
    ensure_demo_roles()
    ensure_demo_tenant_b()
    yield org
    Base.metadata.drop_all(engine)
    engine.dispose()


@pytest.fixture()
def db():
    session = SessionLocal()
    try:
        yield session
    finally:
        session.rollback()
        session.close()


@pytest.fixture()
def org(_schema):
    return _schema


@pytest.fixture()
def org_id(org) -> str:
    return org.id


@pytest.fixture()
def client():
    from fastapi.testclient import TestClient

    from app.main import app

    with TestClient(app) as test_client:
        yield test_client


@pytest.fixture()
def llm():
    from app.llm.registry import get_llm

    return get_llm()
