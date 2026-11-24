"""运维面（T2）：API docs 开关 + /health/deps、/health/workers 的 token/本机限制。"""
from __future__ import annotations

from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from app.core.config import Settings, settings
from app.main import _health_access_allowed, create_app

TOKEN = "s3cret-token-123456"


def _request(host: str | None, headers: dict[str, str] | None = None):
    return SimpleNamespace(
        client=SimpleNamespace(host=host) if host is not None else None,
        headers=headers or {},
    )


def _client() -> TestClient:
    return TestClient(create_app())


# --------------------------------------------------------------------------- #
# docs 开关
# --------------------------------------------------------------------------- #
def test_docs_enabled_in_dev(monkeypatch):
    monkeypatch.setattr(settings, "app_env", "dev")
    monkeypatch.setattr(settings, "enable_api_docs", True)
    with _client() as client:
        assert client.get("/docs").status_code == 200
        assert client.get("/redoc").status_code == 200
        assert client.get("/openapi.json").status_code == 200


@pytest.mark.parametrize("app_env", ["prod", "production", " prod ", " Production "])
def test_docs_forced_off_in_prod(monkeypatch, app_env):
    monkeypatch.setattr(settings, "app_env", app_env)
    monkeypatch.setattr(settings, "enable_api_docs", True)  # 生产也不许开
    with _client() as client:
        for path in ("/docs", "/redoc", "/openapi.json"):
            assert client.get(path).status_code == 404, f"{path} 在 {app_env} 必须 404"
        assert client.get("/health").status_code == 200


def test_docs_can_be_disabled_in_dev(monkeypatch):
    monkeypatch.setattr(settings, "app_env", "dev")
    monkeypatch.setattr(settings, "enable_api_docs", False)
    with _client() as client:
        assert client.get("/docs").status_code == 404
        # redoc 也要 404，不能被 SPA catch-all 吞成 index.html
        assert client.get("/redoc").status_code == 404
        assert client.get("/openapi.json").status_code == 404


# --------------------------------------------------------------------------- #
# health token / 本机限制
# --------------------------------------------------------------------------- #
def test_health_public_but_details_local_testclient(client):
    assert client.get("/health").status_code == 200
    assert client.get("/health/deps").status_code == 200
    assert client.get("/health/workers").status_code == 200


def test_health_token_required_when_configured(client, monkeypatch):
    monkeypatch.setattr(settings, "health_token", TOKEN)

    missing = client.get("/health/deps")
    assert missing.status_code == 403
    assert missing.json()["detail"]["code"] == "PERMISSION_DENIED"
    assert "checks" not in missing.json()["detail"]

    wrong = client.get("/health/workers", headers={"X-Health-Token": "wrong"})
    assert wrong.status_code == 403

    ok = client.get("/health/deps", headers={"X-Health-Token": TOKEN})
    assert ok.status_code == 200
    assert TOKEN not in ok.text

    # /health 不需要 token
    assert client.get("/health").status_code == 200


def test_health_token_rejects_non_ascii_without_500(client, monkeypatch):
    """latin-1 头值可能是非 ASCII；比较必须编码成 bytes，否则 TypeError→500。"""
    monkeypatch.setattr(settings, "health_token", TOKEN)

    response = client.get("/health/deps", headers={b"X-Health-Token": b"\xff\xfe"})

    assert response.status_code == 403, response.text
    assert response.json()["detail"]["code"] == "PERMISSION_DENIED"


def test_health_token_is_not_in_settings_repr(monkeypatch):
    monkeypatch.setattr(settings, "health_token", TOKEN)
    assert TOKEN not in repr(settings)


def test_health_token_config_validates_and_strips():
    with pytest.raises(ValidationError):
        Settings(_env_file=None, health_token="short")
    parsed = Settings(_env_file=None, health_token="  " + TOKEN + "  ")
    assert parsed.health_token == TOKEN


def test_health_details_reject_non_local_http_without_token():
    with TestClient(create_app(), client=("203.0.113.5", 12345)) as client:
        response = client.get("/health/deps")
        assert response.status_code == 403, response.text
        assert response.json()["detail"]["code"] == "PERMISSION_DENIED"
        assert client.get("/health").status_code == 200


@pytest.mark.parametrize(
    ("host", "token", "headers", "expected"),
    [
        ("127.0.0.1", "", {}, True),
        ("::1", "", {}, True),
        ("testclient", "", {}, True),
        ("203.0.113.5", "", {}, False),
        (None, "", {}, False),
        ("203.0.113.5", TOKEN, {"X-Health-Token": TOKEN}, True),
        ("203.0.113.5", TOKEN, {"X-Health-Token": "wrong"}, False),
        ("203.0.113.5", TOKEN, {}, False),
    ],
)
def test_health_access_policy(monkeypatch, host, token, headers, expected):
    monkeypatch.setattr(settings, "health_token", token)
    assert _health_access_allowed(_request(host, headers)) is expected
