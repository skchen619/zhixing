"""指标展示顺序：按 PDF 里的项目名位置，而不是 metric_code 字母序。"""
from __future__ import annotations

import json
from types import SimpleNamespace

from app.core.storage import get_storage
from app.modules.intake import service


def test_metric_positions_follow_pdf_table_order():
    raw = {
        "pages": [
            {"page_no": 1, "text": "报告头 03 体质指数 (BMI) 25.0 05 收缩压 118 08 空腹血糖 5.1"},
            {"page_no": 2, "text": "13 低密度脂蛋白 (LDL-C) 2.6 14 谷丙转氨酶 (ALT) 47 15 谷草转氨酶 (AST) 24"},
        ]
    }
    key = get_storage().save_bytes(
        json.dumps(raw, ensure_ascii=False).encode("utf-8"),
        prefix="rawtext", filename="order-test.json",
    )
    report = SimpleNamespace(raw_text_key=key)
    metrics = [
        SimpleNamespace(id="m_ast", metric_code="ast", name_cn="天门冬氨酸氨基转移酶",
                        source_quote="15 谷草转氨酶 (AST) 24", page_no=2),
        SimpleNamespace(id="m_alt", metric_code="alt", name_cn="丙氨酸氨基转移酶",
                        source_quote="14 谷丙转氨酶 (ALT) 47", page_no=2),
        SimpleNamespace(id="m_bmi", metric_code="bmi", name_cn="体质指数",
                        source_quote="03 体质指数 (BMI) 25.0", page_no=1),
    ]
    revision = SimpleNamespace(metrics=metrics)

    positions = service._metric_source_positions(report, revision)

    ordered = sorted(metrics, key=lambda m: positions[m.id])
    assert [m.metric_code for m in ordered] == ["bmi", "alt", "ast"]
