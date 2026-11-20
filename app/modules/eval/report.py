"""评测报告渲染：把指标字典按「抽取 / 判定 / 检索 / 生成 / 系统」五层排版成 markdown。

为什么单拎一个 report 模块：
1) 跑批函数（runner）只管算和落库，排版变化不应该动到评测逻辑；
2) 面试演示时 report.md 是唯一"给人看"的产物，四层结构能讲清"错在哪一层"；
3) metrics.csv 给机器做趋势对比，report.md 给人读——职责分开。
"""
from __future__ import annotations

import datetime as dt
from collections.abc import Mapping
from pathlib import Path
from typing import Any

# 层的展示顺序：从"数据进得来"到"系统跑得动"，符合排查问题的顺序。
LAYERS: list[tuple[str, str]] = [
    ("extraction", "抽取层（体检报告 → 结构化指标）"),
    ("judgment", "判定层（指标 → 正常/偏高/偏低）"),
    ("retrieval", "检索层（问题 → 指南条款）"),
    ("generation", "生成层（指南依据 → 可溯源建议 / 拒答）"),
    ("system", "系统层（延迟 / 成本）"),
]

# 指标 → 层：用前缀规则，新增指标只要命名守规范就会自动归层。
_LAYER_RULES: list[tuple[str, tuple[str, ...]]] = [
    ("extraction", ("field_",)),
    ("judgment", ("judgment_",)),
    ("retrieval", ("recall_", "mrr")),
    ("generation", ("citation_", "refusal_")),
    ("system", ("latency_", "cost_")),
]

# 一句人话口径：报告里直接展示，避免"数字好看但没人知道怎么算"。
METRIC_DOCS: dict[str, str] = {
    "field_precision": "抽出来的指标里，(数值+单位) 都正确的比例。分母=预测条数。",
    "field_recall": "金标准指标里被正确抽出的比例。分母=金标准条数。",
    "field_f1": "precision 与 recall 的调和平均，抽取层主指标。",
    "judgment_accuracy": "异常判定（normal/high/low）与金标准一致的比例，分母=金标准指标数。",
    "recall_at_5": "Top5 检索命中里覆盖到的金标准条款比例。",
    "mrr": "金标准条款在召回列表中的排名倒数（排第 1 = 1.0，排第 2 = 0.5，未出现 = 0）。",
    "citation_accuracy": "claims 中「verified 且至少带 1 个 evidence_chunk_ids」的占比，即可溯源率。",
    "refusal_correctness": "期望拒答时系统给出非空 refusal_reason 记为 1，否则 0。",
    "latency_ms_p50": "本次 run 期间 ai_trace 记录的中位延迟（无模型调用记 0）。",
    "latency_ms_p95": "本次 run 期间 ai_trace 的 P95 延迟（最近秩法，无调用记 0）。",
    "cost_cny_total": "本次 run 期间 ai_trace 记录的成本合计（元）。",
}

# 面试时最先被问的数字：放在报告最上面，一眼能看到主线。
KPI_METRICS = [
    "field_f1",
    "judgment_accuracy",
    "recall_at_5",
    "mrr",
    "citation_accuracy",
    "refusal_correctness",
    "latency_ms_p95",
    "cost_cny_total",
]


def layer_of(metric_name: str) -> str:
    """按命名前缀归层；不在规则里的指标统一进"其他"，不静默丢掉。"""
    name = str(metric_name or "")
    for layer, prefixes in _LAYER_RULES:
        if any(name.startswith(prefix) for prefix in prefixes):
            return layer
    return "other"


def _as_value_count(raw: Any) -> tuple[float | None, int | None]:
    """兼容两种入参：纯数值，或 summarize() 的 {mean,count,min,max} 结构。"""
    if isinstance(raw, Mapping):
        value = raw.get("mean", raw.get("value"))
        count = raw.get("count")
        try:
            value_num = None if value is None else float(value)
        except (TypeError, ValueError):
            value_num = None
        return value_num, int(count) if count is not None else None
    try:
        return (None if raw is None else float(raw)), None
    except (TypeError, ValueError):
        return None, None


def _format_value(metric_name: str, value: float | None) -> str:
    if value is None:
        return "—"
    if metric_name.startswith("latency_"):
        return f"{value:.1f} ms"
    if metric_name.startswith("cost_"):
        return f"{value:.4f} 元"
    return f"{value:.4f}"


def _render_metric_table(names: list[str], metrics: Mapping[str, Any]) -> list[str]:
    if not names:
        return ["（本次 run 没有该层指标：多半是上游模块未就绪，见下方「跳过项」）", ""]
    lines = ["| 指标 | 口径 | 值 | 样本数 |", "| --- | --- | ---: | ---: |"]
    for name in names:
        value, count = _as_value_count(metrics.get(name))
        lines.append(
            f"| `{name}` | {METRIC_DOCS.get(name, '—')} | {_format_value(name, value)} | "
            f"{count if count is not None else '—'} |"
        )
    lines.append("")
    return lines


def render_report(metrics: Mapping[str, Any], *, title: str,
                  extra_notes: str | list[str] | None = None) -> str:
    """渲染 markdown 报告文本（纯函数，单测可直接比对内容）。"""
    notes = [extra_notes] if isinstance(extra_notes, str) else list(extra_notes or [])
    generated_at = dt.datetime.now(dt.timezone.utc).astimezone().strftime("%Y-%m-%d %H:%M:%S %z")

    lines: list[str] = [f"# {title}", "", f"> 生成时间：{generated_at}　|　指标口径见 `docs/EVAL.md`", ""]

    # 关键指标速览：只列"这层算出了数"的指标，缺的留空并在分节解释。
    present_kpi = [name for name in KPI_METRICS if name in metrics]
    if present_kpi:
        lines.extend(["## 关键指标速览", "", "| 指标 | 值 |", "| --- | ---: |"])
        for name in present_kpi:
            value, _count = _as_value_count(metrics.get(name))
            lines.append(f"| `{name}` | {_format_value(name, value)} |")
        lines.append("")

    lines.extend(["## 分层指标", ""])
    grouped: dict[str, list[str]] = {layer: [] for layer, _label in LAYERS}
    grouped["other"] = []
    for name in metrics:
        grouped.setdefault(layer_of(name), []).append(name)

    for layer, label in LAYERS:
        lines.append(f"### {label}")
        lines.append("")
        lines.extend(_render_metric_table(sorted(grouped.get(layer, [])), metrics))

    if grouped["other"]:
        lines.extend(["### 其他指标", ""])
        lines.extend(_render_metric_table(sorted(grouped["other"]), metrics))

    lines.extend(["## 说明（数据规模 / 跳过项 / 环境）", ""])
    if notes:
        lines.extend(f"- {note}" for note in notes)
    else:
        lines.append("- 无")
    lines.append("")
    lines.append("---")
    lines.append("")
    lines.append("*本报告由 `app/modules/eval/report.py` 生成；"
                 "指标均为纯函数计算，可用 `tests/test_eval.py` 的手算对照复核。*")
    lines.append("")
    return "\n".join(lines)


def write_report(metrics: Mapping[str, Any], out_path: Path, *, title: str,
                 extra_notes: str | list[str] | None = None) -> Path:
    """把报告写到 out_path（自动建父目录），返回写入路径。"""
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(render_report(metrics, title=title, extra_notes=extra_notes),
                        encoding="utf-8")
    return out_path


__all__ = ["render_report", "write_report", "layer_of", "LAYERS", "METRIC_DOCS", "KPI_METRICS"]
