"""端到端引用率评测：真的走一遍「上传 → 三级门禁 → 方案生成 → 引用校验」。

为什么单独一个脚本：`run_eval.py` 的抽取/检索用例是**隔离**评测（不落业务数据），
但「引用准确率」只有在完整链路上才有意义——它同时依赖抽取结果、指南语料和校验阈值。
这个脚本就是给简历上那个「引用准确率 X%」提供可复跑出处的。

    python scripts/eval_citation.py --dataset data/eval/base --limit 5
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

from sqlalchemy import select  # noqa: E402

from app.core.bootstrap import bootstrap_all  # noqa: E402
from app.core.db import SessionLocal  # noqa: E402
from app.core.seed import seed_demo_guideline, seed_metric_dict  # noqa: E402
from app.models import Org  # noqa: E402
from app.models.plan import CLAIM_NEEDS_HUMAN, CLAIM_REJECTED, CLAIM_VERIFIED  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description="端到端引用率评测")
    parser.add_argument("--dataset", type=Path, default=ROOT / "data" / "eval" / "base")
    parser.add_argument("--limit", type=int, default=5, help="最多跑几份报告（默认 5）")
    parser.add_argument("--out", type=Path, default=None)
    args = parser.parse_args()

    bootstrap_all()
    with SessionLocal() as db:
        seed_metric_dict(db)
        org = db.scalar(select(Org).where(Org.slug == "demo"))
        assert org is not None, "演示机构未初始化"
        seed_demo_guideline(db, org.id)
        db.commit()
        org_id = org.id

    from app.modules.eval.metrics import citation_accuracy
    from app.modules.intake import service as intake
    from app.modules.plan.generator import generate_plan

    labels = [
        json.loads(line)
        for line in (args.dataset / "labels.jsonl").read_text("utf-8").splitlines()
        if line.strip()
    ]
    cases = [row for row in labels if row.get("kind") == "extraction"][: args.limit]

    rows: list[dict] = []
    claim_total = 0
    status_total: dict[str, int] = {}
    plan_refusals = 0

    for case in cases:
        pdf_path = args.dataset / case["pdf"]
        data = pdf_path.read_bytes()
        with SessionLocal() as db:
            report, _job, _created = intake.create_report(
                db, org_id=org_id, customer_id=None, filename=pdf_path.name, data=data,
                report_date=None,
            )
            db.commit()
            detail = intake.get_report_detail(db, report.id, org_id=org_id)
            metrics = detail["current_revision"]["metrics"]
            if not metrics:
                rows.append({"case": pdf_path.stem, "claims": 0, "note": "抽取为空，跳过"})
                continue
            # 幂等重跑：这份报告的 sha 之前传过且已生效时，直接复用生效修订，
            # 不再走一遍门禁（门禁本身会拦「非 draft 不能确认」，重复跑就会卡在这里）。
            already_effective = detail["report"].get("effective_revision_id")
            if already_effective:
                revision_id = str(already_effective)
            else:
                intake.confirm_basic(db, report.id, org_id=org_id, actor_id="eval", patch={})
                db.commit()
                intake.review_metrics(
                    db, report.id, org_id=org_id, actor_id="eval",
                    items=[{"metric_code": m["metric_code"], "action": "adopted"} for m in metrics],
                )
                db.commit()
                revision = intake.confirm_effective(db, report.id, org_id=org_id, actor_id="eval")
                db.commit()
                revision_id = revision.id

            plan = generate_plan(db, org_id=org_id, revision_id=revision_id,
                                 start_date=dt.date.today())
            db.commit()
            claims = list(plan.claims)
            payload = [
                {
                    "evidence_chunk_ids": list(claim.evidence_chunk_ids or []),
                    "verified": claim.status == CLAIM_VERIFIED,
                }
                for claim in claims
            ]
            for claim in claims:
                status_total[claim.status] = status_total.get(claim.status, 0) + 1
            claim_total += len(payload)
            if plan.refusal_reason:
                plan_refusals += 1
            rows.append({
                "case": pdf_path.stem,
                "metrics": len(metrics),
                "claims": len(payload),
                "verified": sum(1 for c in payload if c["verified"]),
                "citation_accuracy": citation_accuracy({}, payload),
                "refused": bool(plan.refusal_reason),
                "tasks": len(plan.tasks),
            })

    overall = (
        sum(row["verified"] for row in rows if row.get("claims")) / claim_total if claim_total else 0.0
    )
    print("=" * 72)
    print(f"端到端引用率评测：{len(rows)} 份报告，claim 总数 {claim_total}")
    print("=" * 72)
    for row in rows:
        if not row.get("claims"):
            print(f"  {row['case']}: {row.get('note')}")
            continue
        print(f"  {row['case']}: 指标 {row['metrics']} 项 → claim {row['claims']} 条，"
              f"可溯源 {row['verified']}，拒答={row['refused']}，任务 {row['tasks']} 条")
    print("-" * 72)
    print(f"  引用准确率（可溯源率）: {overall:.4f}")
    print(f"  claim 校验分布        : {status_total}")
    print(f"  方案拒答率            : {plan_refusals}/{len(rows)}")
    print(f"  人工介入率(needs_human): "
          f"{status_total.get(CLAIM_NEEDS_HUMAN, 0)}/{claim_total}")
    print(f"  被校验拦下的幻觉引用   : {status_total.get(CLAIM_REJECTED, 0)} 条")

    out_dir = args.out or (args.dataset.parent / "citation")
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "citation_eval.json").write_text(
        json.dumps({"rows": rows, "overall": overall, "status": status_total,
                    "claim_total": claim_total}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    print(f"\n结果已写入：{out_dir / 'citation_eval.json'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
