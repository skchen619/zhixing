"""入口脚本的 service 调用契约：签名加了必填 org_id 后，脚本不能漏传。

scripts/ 是 demo/评测入口，pytest 不会执行它们；用 AST 做一次静态契约检查，
防止「测试全绿但 python scripts/smoke_e2e.py 一跑就 TypeError」。
"""
from __future__ import annotations

import ast
from pathlib import Path

SCRIPTS_DIR = Path(__file__).resolve().parents[1] / "scripts"

# 这些 service 函数在 v0.7 起要求 keyword-only 的 org_id
REQUIRE_ORG = {
    "get_report_detail",
    "confirm_basic",
    "review_metrics",
    "confirm_effective",
    "open_original",
    "reparse_report",
    "get_plan",
    "approve_plan",
    "reject_plan",
    "get_guideline_detail",
    "upsert_checkin",
    "get_checkins",
    "list_reports",
    "metrics_summary",
    "generate_plan",
    "list_plans",
    "list_guidelines",
    "metric_trend",
    "review_diff",
    "overview",
    "ingest_guideline",
}


def _needs_org_call(node: ast.Call) -> str | None:
    func = node.func
    if isinstance(func, ast.Attribute) and func.attr in REQUIRE_ORG:
        return func.attr
    if isinstance(func, ast.Name) and func.id in REQUIRE_ORG:
        return func.id
    return None


def test_scripts_pass_org_id_to_scoped_service_calls():
    failures: list[str] = []
    for path in sorted(SCRIPTS_DIR.glob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            name = _needs_org_call(node)
            if name is None:
                continue
            if not any(keyword.arg == "org_id" for keyword in node.keywords):
                failures.append(f"{path.name}:{node.lineno} {name}() 缺少 org_id")

    assert not failures, "入口脚本漏传 org_id（运行时会 TypeError）：\n" + "\n".join(failures)
