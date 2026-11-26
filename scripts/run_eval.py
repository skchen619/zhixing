"""CLI：跑一次离线评测并打印指标表。

用法（在项目根目录跑）：
    python scripts/run_eval.py --dataset data/eval/base --limit 3 --name baseline
    python scripts/run_eval.py --dataset data/eval/smoke --limit 1 --name smoke

脚本自己负责三件"跑批前置"：
1) 把项目根塞进 sys.path（不依赖 pip install -e .）；
2) 读 .env（没有就用 app/core/config.py 的默认值），保证 SQLite + fake 模型也能跑；
3) bootstrap_all() 建表 + 确保演示机构存在，否则 EvalRun 外键没有 org 可挂。
"""
from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _ensure_import_path() -> None:
    if str(ROOT) not in sys.path:
        sys.path.insert(0, str(ROOT))


def _load_dotenv() -> None:
    """极简 .env 读取：只补未设置的变量，不覆盖显式环境变量。

    刻意不用 python-dotenv 的自动加载——app/core/config.py 自己就支持 env_file，
    这里显式读取只是为了让「先 dotenv 后 import config」的顺序可控（settings 是单例）。
    """
    env_file = ROOT / ".env"
    if not env_file.exists():
        return
    for raw_line in env_file.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="智行离线评测跑批")
    parser.add_argument("--dataset", default="data/eval/base", help="评测集目录（相对项目根）")
    parser.add_argument("--limit", type=int, default=None,
                        help="只跑前 N 条（按 ext→qa→refusal 轮转排序，limit=3 覆盖三类）")
    parser.add_argument("--name", default="baseline", help="run 名，同时是报告输出目录名")
    parser.add_argument("--config", default=None,
                        help="消融配置 JSON 字符串（如 {\"chunk\":\"clause\"}），记录到 EvalRun")
    return parser


def _print_result(result: dict) -> None:
    print("=" * 64)
    print(f"评测完成：{result['name']}（run_id={result['run_id']}，用例 {result['case_total']} 条）")
    print("=" * 64)
    metrics = result.get("metrics") or {}
    if metrics:
        width = max(len(name) for name in metrics) + 2
        print(f"{'指标':<{width}}{'值':>10}")
        print("-" * (width + 10))
        for name in sorted(metrics):
            value = metrics[name]
            print(f"{name:<{width}}{value:>10.4f}")
    else:
        print("（没有任何指标落库：三类上游模块都不可用时会出现这种情况）")
    print("-" * 64)
    print(f"metrics.csv：{result.get('metrics_csv')}")
    print(f"report.md  ：{result.get('report_path')}")
    skipped = result.get("skipped") or []
    if skipped:
        print("跳过项：")
        for item in skipped:
            print(f"  - {item.get('component')}（{item.get('case_count')} 条）：{item.get('reason')}")
    for note in result.get("guideline_notes") or []:
        print(f"  说明：{note}")


def main(argv: list[str] | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")

    args = build_parser().parse_args(argv)
    _load_dotenv()   # 必须在 import app.core.config 之前
    _ensure_import_path()

    import json

    from app.core.bootstrap import bootstrap_all
    from app.core.db import SessionLocal
    from app.modules.eval.runner import run_eval

    dataset_dir = Path(args.dataset)
    if not dataset_dir.is_absolute():
        dataset_dir = ROOT / dataset_dir
    if not (dataset_dir / "labels.jsonl").exists():
        print(f"[run_eval] 评测集不存在：{dataset_dir}")
        print("  先跑：python scripts/make_eval_set.py --out "
              f"{args.dataset} --extraction 20 --qa 20 --refusal 20")
        return 2

    config = None
    if args.config:
        try:
            config = json.loads(args.config)
        except json.JSONDecodeError as exc:
            print(f"[run_eval] --config 不是合法 JSON：{exc}")
            return 2

    bootstrap_all()  # 建表 + 演示机构；脚本独立运行不依赖 uvicorn lifespan
    try:
        with SessionLocal() as db:
            result = run_eval(db, dataset_dir=dataset_dir, limit=args.limit,
                              name=args.name, config=config)
    except Exception as exc:  # noqa: BLE001 - CLI 顶层兜底
        print(f"[run_eval] 跑批失败：{type(exc).__name__}: {exc}")
        return 1

    _print_result(result)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
