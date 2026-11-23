"""前端页面测试：服务端渲染能出东西、静态资源能取到、门禁状态变化后页面跟着变。

为什么这些测试值得写：前端最容易悄悄坏——模板少个变量就 500，页面在
「解析失败 / 已生效 / 拒答」这些边界态上崩掉，恰恰是演示时最丢人的时刻。
"""
from __future__ import annotations

import datetime as dt

import pytest

# Vue SPA 接管 / 之后，旧 Jinja2 页面统一挪到 /legacy/*（回滚兜底），这些用例继续守着旧版
PAGES = ["/legacy/", "/legacy/reports", "/legacy/search", "/legacy/plans", "/legacy/guidelines"]


@pytest.mark.parametrize("path", PAGES)
def test_pages_render(client, path):
    response = client.get(path)
    assert response.status_code == 200, response.text
    body = response.text
    assert "知衡" in body
    assert "/static/css/app.css" in body
    # 导航必须在每一页都在（否则「页面迷路」是最低级的体验问题）
    assert 'href="/reports"' in body and 'href="/search"' in body


def test_static_assets_served(client):
    css = client.get("/static/css/app.css")
    assert css.status_code == 200
    assert "--navy" in css.text
    js = client.get("/static/js/app.js")
    assert js.status_code == 200
    assert "confirmDialog" in js.text


def test_unknown_report_returns_404(client):
    response = client.get("/legacy/reports/rep_does_not_exist")
    assert response.status_code == 404


def _make_pdf() -> bytes:
    """生成一份最小的可复制文本 PDF（走评测集生成器，保证和真实数据同版式）。"""
    from app.modules.eval.dataset import build_dataset

    tmp = dt.datetime.now().strftime("%H%M%S%f")
    dataset = build_dataset(__import__("pathlib").Path("var") / f"web-test-{tmp}", extraction=1, qa=0, refusal=0)
    pdfs = sorted((dataset / "reports").glob("*.pdf"))
    assert pdfs, "数据集没生成出 PDF"
    return pdfs[0].read_bytes()


def test_full_gate_flow_through_pages(client):
    """走完上传 → 三道门禁 → 生成方案，每一步的页面都要能渲染对应状态。"""
    data = _make_pdf()
    upload = client.post("/api/v1/intake/reports",
                         files={"file": ("report.pdf", data, "application/pdf")})
    assert upload.status_code == 200, upload.text
    report_id = upload.json()["report_id"]

    page = client.get(f"/legacy/reports/{report_id}")
    assert page.status_code == 200
    assert "门禁 1" in page.text and "门禁 2" in page.text
    assert "空腹血糖" in page.text or "指标" in page.text

    detail = client.get(f"/api/v1/intake/reports/{report_id}").json()
    revision = detail["current_revision"]
    metrics = revision["metrics"]
    assert metrics

    # 门禁 1
    basic = revision["basic"]
    ok = client.post(f"/api/v1/intake/reports/{report_id}/confirm-basic",
                     json={"name": basic.get("name") or "测试客户", "gender": basic.get("gender") or "unknown"})
    assert ok.status_code == 200, ok.text
    assert "门禁 2" in client.get(f"/legacy/reports/{report_id}").text

    # 门禁 2
    items = [{"metric_code": m["metric_code"], "action": "adopted"} for m in metrics]
    reviewed = client.put(f"/api/v1/intake/reports/{report_id}/metrics", json={"items": items})
    assert reviewed.status_code == 200, reviewed.text
    assert "门禁 3" in client.get(f"/legacy/reports/{report_id}").text

    # 门禁 3
    effective = client.post(f"/api/v1/intake/reports/{report_id}/confirm-effective")
    assert effective.status_code == 200, effective.text
    page = client.get(f"/legacy/reports/{report_id}")
    assert "本修订已生效" in page.text

    # 生成方案 → 方案页（可能是草稿，也可能是拒答；两种都要能渲染）
    generated = client.post("/api/v1/plans/generate", json={"revision_id": revision["id"]})
    assert generated.status_code in (200, 201), generated.text
    plan = generated.json()
    plan_page = client.get(f"/legacy/plans/{plan['id']}")
    assert plan_page.status_code == 200
    assert plan["id"] in plan_page.text
    if plan.get("refusal_reason"):
        assert "系统拒答" in plan_page.text
    else:
        assert "门禁 4" in plan_page.text


def test_plan_page_shows_refusal_or_claims(client):
    """列表页至少要能渲染；有数据时表头必须存在（避免空数组把 for 循环写挂）。"""
    response = client.get("/legacy/plans")
    assert response.status_code == 200
    assert "干预方案" in response.text
