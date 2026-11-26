"""CLI：生成合成评测集（体检报告 PDF + 金标准 labels.jsonl + 指南语料）。

用法（在项目根目录跑）：
    python scripts/make_eval_set.py --out data/eval/base --extraction 20 --qa 20 --refusal 20
    python scripts/make_eval_set.py --out data/eval/smoke --extraction 2 --qa 2 --refusal 1

为什么用脚本而不是 pytest fixture 造数：
评测集是"会进 git 的资产"，面试时能直接指着 labels.jsonl 讲金标准怎么定；
脚本 + 固定 seed 保证任何人 clone 下来跑同一条命令，得到同一份数据。
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

# 允许 `python scripts/make_eval_set.py` 直接跑（不需要先 pip install -e .）
ROOT = Path(__file__).resolve().parents[1]


def _ensure_import_path() -> None:
    if str(ROOT) not in sys.path:
        sys.path.insert(0, str(ROOT))


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="生成智行合成评测集（固定 seed 可复跑）")
    parser.add_argument("--out", default="data/eval/base",
                        help="输出目录（相对项目根），默认 data/eval/base")
    parser.add_argument("--extraction", type=int, default=20, help="抽取用例条数（每份 PDF 一条）")
    parser.add_argument("--qa", type=int, default=20, help="检索问答用例条数")
    parser.add_argument("--refusal", type=int, default=20, help="拒答用例条数")
    parser.add_argument("--seed", type=int, default=20261120, help="随机种子，默认 20261120")
    return parser


def main(argv: list[str] | None = None) -> int:
    # Windows 管道默认 GBK：显式 UTF-8，避免中文输出在 CI/终端里乱码
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")

    args = build_parser().parse_args(argv)
    _ensure_import_path()

    from app.modules.eval.dataset import build_dataset, load_labels, load_meta

    out_dir = Path(args.out)
    if not out_dir.is_absolute():
        out_dir = ROOT / out_dir

    try:
        dataset_dir = build_dataset(
            out_dir,
            extraction=args.extraction,
            qa=args.qa,
            refusal=args.refusal,
            seed=args.seed,
        )
    except Exception as exc:  # noqa: BLE001 - CLI 顶层兜底：打印可读原因而不是裸栈
        print(f"[make_eval_set] 生成失败：{type(exc).__name__}: {exc}")
        return 1

    labels = load_labels(dataset_dir)
    meta = load_meta(dataset_dir)
    counts = meta.get("counts", {})
    print(f"[make_eval_set] 已生成：{dataset_dir}")
    print(f"  用例：extraction={counts.get('extraction')} qa={counts.get('qa')} "
          f"refusal={counts.get('refusal')} total={len(labels)}")
    print(f"  随机种子：{meta.get('seed')}；难例画像：{meta.get('coverage', {}).get('profiles')}")
    print(f"  产物：reports/*.pdf（{counts.get('extraction')} 份）、labels.jsonl、"
          f"meta.json、{meta.get('paths', {}).get('guidelines')}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
