"""端到端冒烟：一条命令验证「造数据 → 报告接入 → 三级门禁 → 检索 → 方案 → 签发 → 评测」。

用途有两个：
1. 集成自检：四个模块拼在一起还能不能跑（pytest 单测覆盖不到跨模块协作）；
2. 演示脚本：面试时想现场跑一遍主链路，比点 UI 稳。

    python scripts/smoke_e2e.py
"""
from __future__ import annotations

import datetime as dt
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

# Windows 控制台默认 GBK，脚本里的中文/符号会直接抛 UnicodeEncodeError
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

from sqlalchemy import select  # noqa: E402

from app.core.bootstrap import bootstrap_all  # noqa: E402
from app.core.config import settings  # noqa: E402
from app.core.db import SessionLocal  # noqa: E402
from app.core.seed import seed_demo_guideline, seed_metric_dict  # noqa: E402
from app.models import Customer, ExamReport, ExamRevision, Org, User  # noqa: E402
from app.models.intake import REV_EFFECTIVE, REPORT_EXTRACTED  # noqa: E402


def step(title: str) -> None:
    print(f"\n=== {title} " + "=" * max(4, 56 - len(title)))


def main() -> int:
    ok = True
    bootstrap_all()
    with SessionLocal() as db:
        seed_metric_dict(db)
        org = db.scalar(select(Org).where(Org.slug == "demo"))
        user = None
        if org is not None:
            user = db.scalar(
                select(User).where(
                    User.org_id == org.id,
                    User.email == settings.demo_user_email,
                )
            )
        db.commit()
        if org is None or user is None:
            raise SystemExit("演示机构/用户未初始化，请先运行 scripts/dev_bootstrap.py")
        if seed_demo_guideline(db, org.id) is not None:
            db.commit()

    # 1) 造评测集（同时拿到一份可上传的报告 PDF）
    step("1/7 生成评测集")
    from app.modules.eval.dataset import build_dataset

    dataset_dir = build_dataset(ROOT / "data" / "eval" / "smoke", extraction=3, qa=2, refusal=1)
    labels = [json.loads(line) for line in (dataset_dir / "labels.jsonl").read_text("utf-8").splitlines() if line.strip()]
    print(f"数据集: {dataset_dir}  用例 {len(labels)} 条")

    # 挑一份「异常项最多」的报告：只有存在异常指标，方案生成才有事情可做
    extraction_cases = [row for row in labels if row.get("kind") == "extraction"]

    def abnormal_count(row: dict) -> int:
        return sum(1 for m in row["gold"]["metrics"] if m.get("judgment") not in (None, "normal"))

    best = max(extraction_cases, key=abnormal_count)
    pdf = dataset_dir / best["pdf"]
    data = pdf.read_bytes()
    print(f"选用报告: {pdf.name}  异常项 {abnormal_count(best)} 项")

    with SessionLocal() as db:
        # 2) 报告接入（幂等）
        step("2/7 报告接入")
        from app.modules.intake import service as intake

        report, job, created = intake.create_report(
            db, org_id=org.id, customer_id=None, filename=pdf.name, data=data,
            report_date=dt.date(2026, 9, 1),
        )
        db.commit()
        print(f"report={report.id} job={job.id} created={created} job.status={job.status}")
        report2, job2, created2 = intake.create_report(
            db, org_id=org.id, customer_id=None, filename=pdf.name, data=data,
        )
        db.commit()
        print(f"重复上传 -> report={report2.id} job={job2.id} created={created2}")
        ok &= (job.status == "succeeded" and created is True and created2 is False and report2.id == report.id)

        # 3) 三级门禁
        step("3/7 三级门禁")
        detail = intake.get_report_detail(db, report.id, org_id=org.id)
        rev_detail = detail["current_revision"]
        metrics = rev_detail["metrics"]
        print(f"抽取指标 {len(metrics)} 项，异常 {sum(1 for m in metrics if m['judgment'] != 'normal')} 项")
        basic_patch = {"name": rev_detail["basic"]["name"] or "冒烟客户",
                       "gender": rev_detail["basic"]["gender"]}
        intake.confirm_basic(db, report.id, org_id=org.id, actor_id=user.id, patch=basic_patch)
        db.commit()
        items = [{"metric_code": m["metric_code"], "action": "adopted"} for m in metrics]
        intake.review_metrics(db, report.id, org_id=org.id, actor_id=user.id, items=items)
        db.commit()
        revision = intake.confirm_effective(db, report.id, org_id=org.id, actor_id=user.id)
        db.commit()
        db.refresh(report)
        print(f"生效修订 rev_no={revision.rev_no} status={revision.status} "
              f"report.status={report.status} effective={report.effective_revision_id}")
        ok &= revision.status == REV_EFFECTIVE and report.effective_revision_id == revision.id
        ok &= report.status == REPORT_EXTRACTED or report.status == "effective"

        # 4) 检索
        step("4/7 混合检索")
        from app.modules.kb.retriever import retrieve

        result = retrieve(db, org_id=org.id, query="空腹血糖偏高 饮食 运动 建议")
        print(f"top_score={result.top_score:.3f} hits={len(result.hits)} used_rerank={result.used_rerank}")
        for hit in result.hits[:3]:
            print(f"  - [{hit.score_rerank:.3f}] 第{hit.clause_no}条 {hit.text[:36]}...")
        ok &= len(result.hits) > 0

        # 5) 方案生成
        step("5/7 方案生成（带引用 / 无依据则拒答）")
        from app.modules.plan.generator import generate_plan

        plan = generate_plan(db, org_id=org.id, revision_id=revision.id, start_date=dt.date(2026, 11, 24))
        db.commit()
        claims = plan.claims
        print(f"plan={plan.id} status={plan.status} claims={len(claims)} tasks={len(plan.tasks)} "
              f"refusal={bool(plan.refusal_reason)}")
        if plan.refusal_reason:
            print(f"  拒答原因: {plan.refusal_reason}")
        statuses: dict[str, int] = {}
        for claim in claims:
            statuses[claim.status] = statuses.get(claim.status, 0) + 1
        print(f"  claim 校验分布: {statuses}")

        # 6) 人工签发
        step("6/7 人工签发（冻结快照）")
        from app.modules.plan import service as plan_service

        if plan.refusal_reason:
            print("方案被拒答，跳过签发（这正是期望行为：没依据不能流出）")
        else:
            approved = plan_service.approve_plan(db, plan.id, org_id=org.id, actor_id=user.id,
                                                  note="冒烟验证")
            db.commit()
            print(f"plan.status={approved.status} snapshot={'有' if approved.snapshot_json else '无'} "
                  f"approved_by={approved.approved_by}")
            ok &= approved.status == "approved" and bool(approved.snapshot_json)

        # 7) 评测跑批
        step("7/7 评测跑批（limit=2）")
        from app.modules.eval.runner import run_eval

        summary = run_eval(db, dataset_dir=dataset_dir, limit=2, name="smoke")
        print(f"run={summary['run_id']} cases={summary['case_total']} skipped={summary.get('skipped')}")
        for name, value in sorted(summary["metrics"].items()):
            print(f"  {name}: {value}")

    step("结果")
    print("冒烟通过 ✅" if ok else "冒烟存在失败项 ❌")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
