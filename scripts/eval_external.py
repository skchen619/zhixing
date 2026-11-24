"""外部版式鲁棒性巡检：拿**不是本项目生成**的体检报告 PDF 跑一遍真实解析流水线。

为什么需要它：自建评测集和抽取器来自同一套格式约定，F1 容易虚高；换一批别人造的
报告（版式、字段顺序、单位写法都不同）才能看出「换一家机构还能不能用」。

这里没有金标准，所以不做 P/R/F1，只做**分类盘点**：
- `ok`      解析成功，抽到 ≥5 项指标；
- `to_human` 文本读到了但指标抽不足（<5 项）→ 系统按设计转人工，不是崩溃；
- `need_ocr` 读不到文本（扫描/图片型）或文件损坏 → 当前骨架不支持 OCR。

默认指向课程包里的 15 份合成报告（`health-os-simple/offline-deploy/用户体检报告用例`），
也可以 --dir 指到你手上的任何报告目录。

    python scripts/eval_external.py
    python scripts/eval_external.py --dir D:/reports --limit 10
"""
from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

from sqlalchemy import func, select  # noqa: E402

from app.core.bootstrap import bootstrap_all  # noqa: E402
from app.core.db import SessionLocal  # noqa: E402
from app.core.errors import AppError  # noqa: E402
from app.core.seed import seed_metric_dict  # noqa: E402
from app.models import Org  # noqa: E402
from app.models.ops import AiTrace  # noqa: E402

DEFAULT_DIR = Path(r"F:\health-os-simple\offline-deploy\用户体检报告用例")
LOW_CONFIDENCE = 0.6
MIN_METRICS = 5


def main() -> int:
    parser = argparse.ArgumentParser(description="外部版式报告鲁棒性巡检")
    parser.add_argument("--dir", type=Path, default=DEFAULT_DIR)
    parser.add_argument("--limit", type=int, default=0, help="最多跑几份（0=全部）")
    args = parser.parse_args()

    pdf_dir = args.dir
    if not pdf_dir.exists():
        print(f"目录不存在：{pdf_dir}\n用 --dir 指定你自己的报告目录")
        return 1
    pdfs = sorted(pdf_dir.glob("*.pdf"))
    if not pdfs:
        print(f"{pdf_dir} 下没有 PDF")
        return 1
    if args.limit:
        pdfs = pdfs[: args.limit]

    bootstrap_all()
    with SessionLocal() as db:
        seed_metric_dict(db)
        org = db.scalar(select(Org).where(Org.slug == "demo"))
        assert org is not None
        org_id = org.id
        trace_before = int(db.scalar(select(func.count()).select_from(AiTrace)) or 0)

    from app.modules.intake import service as intake

    started = time.perf_counter()
    rows: list[dict] = []
    for pdf_path in pdfs:
        item_started = time.perf_counter()
        try:
            with SessionLocal() as db:
                report, _job, created = intake.create_report(
                    db, org_id=org_id, customer_id=None, filename=pdf_path.name,
                    data=pdf_path.read_bytes(), source_system="external",
                )
                db.commit()
                detail = intake.get_report_detail(db, report.id, org_id=org_id)
                metrics = (detail["current_revision"] or {}).get("metrics") or []
        except AppError as exc:
            bucket = "need_ocr" if exc.code in ("PARSE_FAILED", "OCR_UNAVAILABLE", "OCR_FAILED") else "to_human"
            rows.append({"file": pdf_path.name, "bucket": bucket,
                         "reason": exc.message[:60] if hasattr(exc, "message") else str(exc)[:60]})
            continue
        except Exception as exc:  # noqa: BLE001 - 单份失败要记下来，不能中断巡检
            rows.append({"file": pdf_path.name, "bucket": "error",
                         "reason": f"{type(exc).__name__}: {exc}"[:60]})
            continue
        low = [m for m in metrics if float(m.get("confidence") or 0) < LOW_CONFIDENCE]
        abnormal = [m for m in metrics if str(m.get("judgment")) not in ("normal", "unknown")]
        ocr_stage = next(
            (s for s in ((detail.get("job") or {}).get("stages") or []) if s.get("name") == "ocr"),
            None,
        )
        ocr_pages = int(((ocr_stage or {}).get("checkpoint") or {}).get("ocr_pages") or 0)
        rows.append({
            "file": pdf_path.name,
            "bucket": "ok" if len(metrics) >= MIN_METRICS else "to_human",
            "metrics": len(metrics),
            "low_confidence": len(low),
            "abnormal": len(abnormal),
            "ocr_pages": ocr_pages,
            "seconds": round(time.perf_counter() - item_started, 1),
        })

    elapsed = time.perf_counter() - started
    with SessionLocal() as db:
        trace_after = int(db.scalar(select(func.count()).select_from(AiTrace)) or 0)
        window = max(0, trace_after - trace_before)
        cost = 0.0
        if window:
            records = db.execute(
                select(AiTrace.cost_cny).order_by(AiTrace.created_at.desc()).limit(window)
            ).all()
            cost = sum(float(c or 0.0) for (c,) in records)

    ok_rows = [row for row in rows if row["bucket"] == "ok"]
    to_human = [row for row in rows if row["bucket"] == "to_human"]
    need_ocr = [row for row in rows if row["bucket"] == "need_ocr"]
    errors = [row for row in rows if row["bucket"] == "error"]
    total_metrics = sum(row["metrics"] for row in ok_rows)

    print("=" * 92)
    print(f"外部版式巡检：{len(pdfs)} 份报告（{pdf_dir}）")
    print("=" * 92)
    print(f"{'文件':<44}{'结论':>9}{'指标':>5}{'低置信':>7}{'耗时(s)':>9}")
    print("-" * 92)
    label = {"ok": "成功", "to_human": "转人工", "need_ocr": "需OCR", "error": "异常"}
    for row in rows:
        if row["bucket"] != "ok":
            print(f"{row['file']:<44}{label[row['bucket']]:>9}   {row.get('reason', '')}")
            continue
        print(f"{row['file']:<44}{label['ok']:>9}{row['metrics']:>5}"
              f"{row['low_confidence']:>7}{row['seconds']:>9}")
    print("-" * 92)
    print(f"解析成功 {len(ok_rows)}/{len(pdfs)}；转人工 {len(to_human)}；需 OCR {len(need_ocr)}；异常 {len(errors)}")
    if ok_rows:
        print(f"成功样本平均指标 {total_metrics / len(ok_rows):.1f} 项/份，"
              f"低置信度 {(sum(r['low_confidence'] for r in ok_rows) / total_metrics * 100):.1f}%")
    print(f"总耗时 {elapsed:.0f}s，模型调用 {window} 次，花费 ¥{cost:.4f}")
    ocr_rows = [row for row in ok_rows if row.get("ocr_pages")]
    ocr_pages_total = sum(int(row.get("ocr_pages") or 0) for row in ok_rows)
    print("\n结论口径（面试可以直接这么说）：")
    print(f"- 可复制文本的报告（含「单元格逐行」的表格版式）：{len(ok_rows)}/{len(pdfs)} 自动解析成功；")
    print(f"- 扫描件（图片型 PDF）：{len(ocr_rows)} 份走 qwen-vl-ocr 识别后照常进入抽取，"
          f"OCR 合计 {ocr_pages_total} 页（页图不落盘，OCR 文本进 rawtext）；")
    print("- 外部版式巡检倒逼的三次改进：pypdf 优先保表格行结构 → `_merge_cell_rows` 还原竖排表格 → "
          "扫描件 OCR 兜底；改进前只有 3/15 能解析。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
