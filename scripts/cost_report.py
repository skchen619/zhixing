"""成本与延迟报表：按 provider / task_type 聚合 ai_trace，回答「一次报告/一次方案到底花多少钱」。

用法：
    python scripts/cost_report.py                 # 全部历史
    python scripts/cost_report.py --since 2026-11-21
    python scripts/cost_report.py --last-run      # 只统计最近一次评测窗口（近似）

为什么单独成脚本：简历上写「单份报告成本 ¥X」必须能指着一条命令复现，
而不是从一堆日志里估。
"""
from __future__ import annotations

import argparse
import datetime as dt
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

from sqlalchemy import func, select  # noqa: E402

from app.core.db import SessionLocal  # noqa: E402
from app.models.ops import AiTrace  # noqa: E402


def percentile(values: list[int], pct: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    index = min(len(ordered) - 1, max(0, round((pct / 100) * (len(ordered) - 1))))
    return float(ordered[index])


def main() -> int:
    parser = argparse.ArgumentParser(description="模型调用成本/延迟报表")
    parser.add_argument("--since", type=str, default=None, help="起始日期，如 2026-11-21")
    parser.add_argument("--task-type", type=str, default=None, help="只看某个任务类型")
    args = parser.parse_args()

    with SessionLocal() as db:
        query = select(AiTrace)
        if args.since:
            since = dt.datetime.fromisoformat(args.since).replace(tzinfo=dt.timezone.utc)
            query = query.where(AiTrace.created_at >= since)
        if args.task_type:
            query = query.where(AiTrace.task_type == args.task_type)
        rows = list(db.scalars(query.order_by(AiTrace.created_at)).all())

    if not rows:
        print("没有调用记录。先跑一次评测或主链路：python scripts/smoke_e2e.py")
        return 1

    print("=" * 82)
    print(f"模型调用报表：共 {len(rows)} 次调用"
          + (f"（since {args.since}）" if args.since else "（全部历史）"))
    print("=" * 82)
    by_task: dict[str, list[AiTrace]] = {}
    for row in rows:
        by_task.setdefault(row.task_type, []).append(row)
    print(f"{'task_type':<22}{'次数':>6}{'输入tok':>10}{'输出tok':>10}{'成本(元)':>12}{'p50(ms)':>10}{'p95(ms)':>10}")
    print("-" * 82)
    total_cost = 0.0
    for task_type, items in sorted(by_task.items(), key=lambda kv: -sum(r.cost_cny for r in kv[1])):
        costs = [r.cost_cny for r in items]
        latencies = [r.latency_ms for r in items]
        total_cost += sum(costs)
        print(f"{task_type:<22}{len(items):>6}{sum(r.input_tokens for r in items):>10}"
              f"{sum(r.output_tokens for r in items):>10}{sum(costs):>12.6f}"
              f"{percentile(latencies, 50):>10.0f}{percentile(latencies, 95):>10.0f}")
    print("-" * 82)
    print(f"{'合计':<22}{len(rows):>6}{sum(r.input_tokens for r in rows):>10}"
          f"{sum(r.output_tokens for r in rows):>10}{total_cost:>12.6f}")

    # 分摊到业务对象：按 ai_trace.related_type 统计
    related = [r for r in rows if r.related_type]
    if related:
        by_rel: dict[str, list[AiTrace]] = {}
        for row in related:
            by_rel.setdefault(row.related_type, []).append(row)
        print("\n按业务对象分摊：")
        for rel, items in sorted(by_rel.items()):
            cost = sum(r.cost_cny for r in items)
            print(f"  {rel:<18} 调用 {len(items):>3} 次，合计 ¥{cost:.6f}，"
                  f"单次均 ¥{cost / len(items):.6f}")

    providers = sorted({r.provider for r in rows})
    print(f"\nprovider: {providers}   prompt_version: {sorted({r.prompt_version for r in rows})}")
    if providers == ["fake"] or total_cost == 0:
        print("提示：当前记录均来自 fake 模型（0 成本）。切到 qwen 后这里才有真实账单。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
