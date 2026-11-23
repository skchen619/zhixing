"""Vue SPA 托管测试（T1）：构建产物能挂上、history 路由刷新不 404、/api 与保留路径不被吞。

为什么值得写：SPA 兜底路由最容易犯的错是「把 /api 的 404 也变成 200 的 index.html」，
以及历史路径刷新直接 404——这两类问题在演示时一个都藏不住。
"""
from __future__ import annotations

from pathlib import Path

import pytest

from app import main as app_main

DIST = app_main.WEB_DIST
HAS_BUILD = (DIST / "index.html").exists()

needs_build = pytest.mark.skipif(
    not HAS_BUILD,
    reason="web/dist 未构建：先 cd web && npm install && npm run build（构建产物不入库）",
)


@needs_build
def test_spa_shell_served(client):
    response = client.get("/")
    assert response.status_code == 200
    body = response.text
    assert 'id="app"' in body, "根路径必须返回 SPA 外壳"
    assert "/assets/" in body, "外壳必须引用构建出来的 assets"
    assert "门禁 1" not in body, "根路径不再是 SSR 页面"


@needs_build
@pytest.mark.parametrize("path", ["/reports", "/reports/rep_any_id", "/plans", "/search", "/guidelines"])
def test_spa_fallback_unknown_path(client, path):
    """history 模式下任意前端路由都要回 index.html，而不是 404。"""
    response = client.get(path)
    assert response.status_code == 200
    assert 'id="app"' in response.text


def test_api_not_swallowed(client):
    """/api 下的未知路径仍然 404，不能被 SPA 兜底成 200 页面。"""
    known = client.get("/api/v1/intake/metrics/summary")
    assert known.status_code == 200
    assert known.headers["content-type"].startswith("application/json")

    unknown = client.get("/api/v1/does-not-exist")
    assert unknown.status_code == 404, "API 未知路径必须 404，不能返回前端 index.html"


def test_reserved_paths_keep_working(client):
    assert client.get("/health").json()["status"] == "ok"
    assert client.get("/health/deps").status_code == 200
    assert client.get("/docs").status_code == 200
    legacy = client.get("/legacy/reports")
    assert legacy.status_code == 200 and "知衡" in legacy.text


def test_missing_build_returns_actionable_hint(client, monkeypatch, tmp_path: Path):
    """没构建时不能 500：给一条能照做的提示（临时把 DIST 指到空目录）。"""
    monkeypatch.setattr(app_main, "WEB_DIST", tmp_path / "not-built")
    response = client.get("/")
    assert response.status_code == 503
    assert "npm run build" in response.json()["detail"]


def test_no_build_redirects_known_pages_to_legacy(client, monkeypatch, tmp_path: Path):
    """没构建前端时，旧 SSR 页面里的 /reports 链接不能变成 503 死胡同：应 302 到 /legacy 对应页。"""
    monkeypatch.setattr(app_main, "WEB_DIST", tmp_path / "not-built")
    for page in ("/reports", "/plans", "/search", "/guidelines"):
        response = client.get(page, follow_redirects=False)
        assert response.status_code in (302, 307), f"{page} 应重定向到 legacy，而不是 {response.status_code}"
        assert response.headers["location"].endswith(f"/legacy{page}")


def test_legacy_without_slash_redirects(client):
    response = client.get("/legacy", follow_redirects=False)
    assert response.status_code in (301, 302, 307)
    assert response.headers["location"].endswith("/legacy/")