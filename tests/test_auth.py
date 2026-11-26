"""本地账号登录：密码哈希、会话令牌、session/demo 模式边界。"""
from __future__ import annotations

import time

import pytest
from pydantic import ValidationError

from app.core.auth import hash_password, issue_session_token, read_session_token, verify_password
from app.core.config import Settings, settings
from app.core.errors import ErrorCode


def test_production_rejects_default_secret_and_password():
    with pytest.raises(ValidationError):
        Settings(_env_file=None, app_env="prod", auth_mode="session",
                 session_secret="short", seed_demo=False)
    with pytest.raises(ValidationError):
        Settings(_env_file=None, app_env="prod", auth_mode="session",
                 session_secret="x" * 32, seed_demo=True,
                 demo_password="zhixing-demo-2026")


def test_production_oidc_requires_https_openid_and_callback_path():
    base = dict(
        _env_file=None,
        app_env="prod",
        auth_mode="oidc",
        seed_demo=False,
        session_secret="x" * 32,
        oidc_client_id="zhixing-web",
        oidc_issuer="https://idp.example.test",
        oidc_redirect_uri="https://app.example.test/api/v1/auth/oidc/callback",
        oidc_scopes="openid email profile",
    )
    Settings(**base)  # 合法配置
    for override in (
        {"oidc_issuer": "http://idp.example.test"},
        {"oidc_redirect_uri": "http://app.example.test/api/v1/auth/oidc/callback"},
        {"oidc_redirect_uri": "https://app.example.test/oauth/callback"},
        {"oidc_scopes": "email profile"},
    ):
        with pytest.raises(ValidationError):
            Settings(**{**base, **override})


def test_password_hash_roundtrip_and_reject_wrong():
    encoded = hash_password("correct horse battery staple")
    assert encoded.startswith("scrypt$")
    assert "correct horse battery staple" not in encoded
    assert verify_password("correct horse battery staple", encoded)
    assert not verify_password("wrong", encoded)
    assert not verify_password("", encoded)
    assert not verify_password("x", None)
    assert not verify_password("x", "not-a-valid-hash")


def test_session_token_tamper_and_expiry(monkeypatch):
    monkeypatch.setattr(settings, "session_secret", "test-secret-" + "x" * 24)
    monkeypatch.setattr(settings, "session_max_age", 60)
    token = issue_session_token("usr_test", epoch=3, now=1000)
    claims = read_session_token(token, now=1000)
    assert claims is not None and claims.uid == "usr_test" and claims.epoch == 3
    assert read_session_token(token + "x", now=1000) is None
    assert read_session_token(token, now=1061) is None
    assert read_session_token(None) is None


def test_session_mode_ignores_x_user_email_and_requires_cookie(client, monkeypatch):
    monkeypatch.setattr(settings, "auth_mode", "session")

    no_cookie = client.get("/api/v1/me", headers={"X-User-Email": "manager@example.com"})
    assert no_cookie.status_code == 401
    assert no_cookie.json()["detail"]["code"] == ErrorCode.UNAUTHORIZED


def test_login_sets_httponly_cookie_and_logout_invalidates(client, monkeypatch):
    monkeypatch.setattr(settings, "auth_mode", "session")

    response = client.post(
        "/api/v1/auth/login",
        json={"email": "manager@example.com", "password": settings.demo_password},
    )
    assert response.status_code == 200, response.text
    assert response.json()["email"] == "manager@example.com"
    assert response.json()["auth_mode"] == "session"
    cookie = response.headers["set-cookie"].lower()
    assert "httponly" in cookie
    assert "samesite=lax" in cookie

    me = client.get("/api/v1/me")
    assert me.status_code == 200
    assert me.json()["role"] == "admin"

    logout = client.post("/api/v1/auth/logout")
    assert logout.status_code == 200
    assert client.get("/api/v1/me").status_code == 401


def test_login_rejects_wrong_password_and_inactive_user(client, monkeypatch, db):
    monkeypatch.setattr(settings, "auth_mode", "session")
    wrong = client.post(
        "/api/v1/auth/login",
        json={"email": "manager@example.com", "password": "wrong-password"},
    )
    assert wrong.status_code == 401
    assert wrong.json()["detail"]["code"] == ErrorCode.UNAUTHORIZED

    from sqlalchemy import select

    from app.models.domain import User

    user = db.scalar(select(User).where(User.email == "consultant@example.com"))
    assert user is not None
    user.is_active = False
    db.commit()
    try:
        disabled = client.post(
            "/api/v1/auth/login",
            json={"email": "consultant@example.com", "password": settings.demo_password},
        )
        assert disabled.status_code == 401
    finally:
        user.is_active = True
        db.commit()


def test_login_unknown_email_is_generic_401(client, monkeypatch):
    monkeypatch.setattr(settings, "auth_mode", "session")
    response = client.post(
        "/api/v1/auth/login",
        json={"email": "nobody@example.com", "password": "anything"},
    )
    assert response.status_code == 401
    assert "邮箱或密码错误" in response.json()["detail"]["message"]


def test_demo_mode_keeps_header_identity(client, monkeypatch):
    monkeypatch.setattr(settings, "auth_mode", "demo")
    response = client.get("/api/v1/me", headers={"X-User-Email": "reviewer@example.com"})
    assert response.status_code == 200
    assert response.json()["role"] == "reviewer"
    assert response.json()["auth_mode"] == "demo"


def test_login_is_disabled_in_demo_mode(client, monkeypatch):
    monkeypatch.setattr(settings, "auth_mode", "demo")
    response = client.post(
        "/api/v1/auth/login",
        json={"email": "manager@example.com", "password": settings.demo_password},
    )
    assert response.status_code == 400


def test_logout_revokes_old_token_server_side(client, db, monkeypatch):
    monkeypatch.setattr(settings, "auth_mode", "session")
    login = client.post(
        "/api/v1/auth/login",
        json={"email": "manager@example.com", "password": settings.demo_password},
    )
    assert login.status_code == 200
    old_cookie = client.cookies.get("zhixing_session")
    assert old_cookie

    assert client.post("/api/v1/auth/logout").status_code == 200
    # 客户端 cookie jar 可能已清；模拟攻击者重放旧 token
    client.cookies.set("zhixing_session", old_cookie)
    assert client.get("/api/v1/me").status_code == 401


def test_login_attempts_are_rate_limited(client, monkeypatch):
    monkeypatch.setattr(settings, "auth_mode", "session")
    monkeypatch.setattr(settings, "rate_limit_login_per_min", 2)
    for _ in range(2):
        response = client.post(
            "/api/v1/auth/login",
            json={"email": "manager@example.com", "password": "wrong-password"},
        )
        assert response.status_code == 401
    blocked = client.post(
        "/api/v1/auth/login",
        json={"email": "manager@example.com", "password": "wrong-password"},
    )
    assert blocked.status_code == 429
    assert blocked.json()["detail"]["code"] == ErrorCode.RATE_LIMITED


def test_expired_token_cookie_is_401(client, monkeypatch):
    monkeypatch.setattr(settings, "auth_mode", "session")
    monkeypatch.setattr(settings, "session_max_age", 1)
    token = issue_session_token("usr_test", now=int(time.time()) - 10)
    client.cookies.set("zhixing_session", token)
    assert client.get("/api/v1/me").status_code == 401
