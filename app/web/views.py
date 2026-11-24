"""前端页面路由（服务端渲染）。

为什么用 Jinja2 + 原生 JS 而不是 Vue SPA：
1. 零构建——clone 下来 `uvicorn` 就能看，不会因为 node_modules / vite 版本把人卡住；
2. 同一个进程、同源，没有 CORS 和 token 中转；
3. 页面骨架由服务端渲染，**没有 JS 也能看清数据**，调试时少一层。
接口契约完全走 `/api/v1/*`，以后换成 Vue 只替换 templates，不动后端。
"""
from __future__ import annotations

from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import HTMLResponse
from fastapi.templating import Jinja2Templates
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.api.deps import get_db
from app.core.config import PROJECT_ROOT, settings
from app.core.errors import AppError, ErrorCode
from app.models import AiTrace, Claim, Customer, ExamReport, Guideline, GuidelineChunk, Plan, User
from app.modules.intake import service as intake_service
from app.modules.kb import service as kb_service
from app.modules.plan import service as plan_service
from app.web import ui

TEMPLATES_DIR = PROJECT_ROOT / "templates"
STATIC_DIR = PROJECT_ROOT / "static"

templates = Jinja2Templates(directory=str(TEMPLATES_DIR))
templates.env.filters["dt"] = ui.fmt_dt
templates.env.filters["money"] = ui.fmt_money
templates.env.filters["number"] = ui.fmt_number
templates.env.filters["short"] = ui.short_id
templates.env.filters["pct"] = ui.fmt_pct
templates.env.globals["st"] = ui.st
templates.env.globals["domain_label"] = ui.domain_label
templates.env.globals["retrieval_min_score"] = settings.retrieval_min_score

router = APIRouter(include_in_schema=False)

# 错误码 → 给运营看的人话。扫描件相关的 4 个码是新加的，页面直接解释「下一步做什么」，
# 而不是只甩一个 OCR_UNAVAILABLE 让人猜。
_ERROR_HINTS = {
    "OCR_UNAVAILABLE": "扫描件需要 OCR：请确认已配置 DASHSCOPE_API_KEY（或设置 OCR_PROVIDER=off 时转人工录入）",
    "OCR_FAILED": "OCR 调用失败（网络或供应商异常）：原始图片未落盘，可重新上传重试",
    "OCR_EMPTY": "OCR 没识别出文字：图片可能过糊/倾斜/整页空白，建议重拍或转人工录入",
    "OCR_PAGE_LIMIT": f"扫描件页数超过自动识别上限（{settings.ocr_max_pages} 页）：请拆分后重新上传",
    "EXTRACTION_FAILED": "抽取到的指标不足：先看 OCR 阶段是否成功，再核对报告版式",
    "PARSE_FAILED": "PDF 解析失败：文件可能损坏或加密，请重新导出后再传",
}


def _error_hint(code: str | None) -> str:
    return _ERROR_HINTS.get(code or "", "")


def _ctx(request: Request, active: str, title: str, subtitle: str = "", **extra) -> dict:
    return {
        "request": request,
        "active": active,
        "title": title,
        "subtitle": subtitle,
        "provider": settings.llm_provider,
        "task_mode": settings.task_mode,
        "user_name": "演示健康管理师",
        "citation_min": settings.citation_min_similarity,
        **extra,
    }


def _demo_user(db: Session) -> User | None:
    user = db.scalar(select(User).where(User.email == settings.demo_user_email))
    if user is not None and not user.is_active:
        raise AppError(ErrorCode.PERMISSION_DENIED, f"演示账号已停用: {user.email}", 403)
    return user


def _demo_org_id(db: Session) -> str:
    """旧版页面只有演示身份：所有查询必须收口到演示机构，不能展示别家数据。"""
    user = _demo_user(db)
    if user is None:  # pragma: no cover - bootstrap 保证存在
        raise HTTPException(status_code=503, detail="演示身份未初始化")
    return user.org_id


def _render(name: str, ctx: dict) -> HTMLResponse:
    return templates.TemplateResponse(request=ctx["request"], name=name, context=ctx)


# ---------------------------------------------------------------------------
# 工作台
# ---------------------------------------------------------------------------
@router.get("/", response_class=HTMLResponse, summary="工作台")
def dashboard(request: Request, db: Session = Depends(get_db)):
    org_id = _demo_org_id(db)
    report_stats = dict(db.execute(
        select(ExamReport.status, func.count())
        .where(ExamReport.org_id == org_id)
        .group_by(ExamReport.status)
    ).all())
    plan_stats = dict(db.execute(
        select(Plan.status, func.count())
        .where(Plan.org_id == org_id)
        .group_by(Plan.status)
    ).all())
    claim_stats = dict(db.execute(
        select(Claim.status, func.count())
        .join(Plan, Plan.id == Claim.plan_id)
        .where(Plan.org_id == org_id)
        .group_by(Claim.status)
    ).all())

    calls, cost, avg_latency = db.execute(
        select(func.count(AiTrace.id),
               func.coalesce(func.sum(AiTrace.cost_cny), 0.0),
               func.coalesce(func.avg(AiTrace.latency_ms), 0.0))
        .where(AiTrace.org_id == org_id)
    ).one()

    recent = db.execute(
        select(ExamReport, Customer.name)
        .join(Customer, ExamReport.customer_id == Customer.id)
        .where(ExamReport.org_id == org_id)
        .order_by(ExamReport.created_at.desc())
        .limit(8)
    ).all()

    visible_guidelines = or_(Guideline.org_id == org_id, Guideline.org_id.is_(None))
    guideline_count = db.scalar(
        select(func.count()).select_from(Guideline).where(visible_guidelines)
    ) or 0
    chunk_count = db.scalar(
        select(func.count()).select_from(GuidelineChunk)
        .join(Guideline, Guideline.id == GuidelineChunk.guideline_id)
        .where(visible_guidelines)
    ) or 0
    pending = sum(report_stats.get(key, 0) for key in ("uploaded", "parsing", "extracted", "reviewing"))
    total_claims = sum(claim_stats.values()) or 0
    verified_rate = (claim_stats.get("verified", 0) / total_claims) if total_claims else 0.0

    return _render("dashboard.html", _ctx(
        request, "dashboard", "工作台", "全周期健康档案 · 今日概览",
        report_stats=report_stats,
        plan_stats=plan_stats,
        claim_stats=claim_stats,
        pending_reports=pending,
        total_claims=total_claims,
        verified_rate=verified_rate,
        calls=calls, cost=cost, avg_latency=avg_latency,
        recent=[{"report": report, "customer_name": name} for report, name in recent],
        guideline_count=guideline_count,
        chunk_count=chunk_count,
        has_data=bool(recent) or guideline_count > 0,
    ))


# ---------------------------------------------------------------------------
# 报告接入与核对
# ---------------------------------------------------------------------------
@router.get("/reports", response_class=HTMLResponse, summary="体检报告列表")
def reports_page(request: Request, db: Session = Depends(get_db)):
    rows = db.execute(
        select(ExamReport, Customer.name)
        .join(Customer, ExamReport.customer_id == Customer.id)
        .where(ExamReport.org_id == _demo_org_id(db))
        .order_by(ExamReport.created_at.desc())
        .limit(60)
    ).all()
    return _render("reports.html", _ctx(
        request, "reports", "体检报告接入", "上传 → 抽取 → 人工核对 → 生效",
        rows=[{"report": report, "customer_name": name} for report, name in rows],
    ))


@router.get("/reports/{report_id}", response_class=HTMLResponse, summary="报告核对详情")
def report_detail_page(report_id: str, request: Request, db: Session = Depends(get_db)):
    org_id = _demo_org_id(db)
    try:
        detail = intake_service.get_report_detail(db, report_id, org_id=org_id)
    except AppError as exc:
        raise HTTPException(status_code=404, detail=exc.message) from exc
    # 解析失败/尚未产出版本时 current_revision 为 None——页面必须能渲染这种「坏状态」，
    # 否则一个失败的 job 会让整个详情页 500，运营看到的就是白屏而不是错误原因。
    revision = detail.get("current_revision") or {
        "id": "", "rev_no": 0, "status": "", "basic": {}, "metrics": [], "doctor_notes": [],
    }
    metrics = revision.get("metrics") or []
    pending = [m for m in metrics if m.get("review_status") == "pending"]
    abnormal = [m for m in metrics if m.get("judgment") not in ("normal", "unknown")]
    low_conf = [m for m in metrics if float(m.get("confidence") or 0) < 0.6]
    # OCR 标记：从 ocr 阶段的 checkpoint 里取。扫描件页要让人工核对时知道「这些字是机器认的」
    job = detail.get("job") or {}
    ocr_stage = next((s for s in (job.get("stages") or []) if s.get("name") == "ocr"), None) or {}
    ocr_checkpoint = ocr_stage.get("checkpoint") or {}
    ocr_pages = int(ocr_checkpoint.get("ocr_pages") or 0)
    ocr_chars = int(ocr_checkpoint.get("ocr_chars") or 0)
    error_code = job.get("error_code")
    return _render("report_detail.html", _ctx(
        request, "reports", "报告核对", detail["report"]["customer_name"] or detail["report"]["id"],
        detail=detail,
        revision=revision,
        basic=revision.get("basic") or {},
        doctor_notes=revision.get("doctor_notes") or [],
        metrics=metrics,
        pending_count=len(pending),
        abnormal_count=len(abnormal),
        low_conf_count=len(low_conf),
        ocr_pages=ocr_pages,
        ocr_chars=ocr_chars,
        error_hint=_error_hint(error_code),
    ))


# ---------------------------------------------------------------------------
# 检索调试台
# ---------------------------------------------------------------------------
@router.get("/search", response_class=HTMLResponse, summary="检索调试台")
def search_page(request: Request, db: Session = Depends(get_db)):
    guidelines = kb_service.list_guidelines(db, org_id=_demo_org_id(db))
    return _render("search.html", _ctx(
        request, "search", "检索调试台", "看召回、看分数、看拒答理由",
        guidelines=guidelines,
        top_k=settings.retrieval_top_k,
        citation_min=settings.citation_min_similarity,
    ))


# ---------------------------------------------------------------------------
# 干预方案
# ---------------------------------------------------------------------------
@router.get("/plans", response_class=HTMLResponse, summary="方案列表")
def plans_page(request: Request, db: Session = Depends(get_db)):
    claim_counts = dict(db.execute(select(Claim.plan_id, func.count()).group_by(Claim.plan_id)).all())
    rows = db.execute(
        select(Plan, Customer.name)
        .join(Customer, Plan.customer_id == Customer.id)
        .where(Plan.org_id == _demo_org_id(db))
        .order_by(Plan.created_at.desc())
        .limit(60)
    ).all()
    return _render("plans.html", _ctx(
        request, "plans", "干预方案", "AI 出草稿，健康管理师签发后才生效",
        rows=[{"plan": plan, "customer_name": name, "claim_count": claim_counts.get(plan.id, 0)}
              for plan, name in rows],
    ))


@router.get("/plans/{plan_id}", response_class=HTMLResponse, summary="方案详情与签发")
def plan_detail_page(plan_id: str, request: Request, db: Session = Depends(get_db)):
    org_id = _demo_org_id(db)
    try:
        plan = plan_service.get_plan(db, plan_id, org_id=org_id)
    except AppError as exc:
        raise HTTPException(status_code=404, detail=exc.message) from exc
    customer = db.get(Customer, plan["customer_id"])
    claims = plan.get("claims") or []
    tasks = plan.get("tasks") or []
    claim_status = {}
    for claim in claims:
        claim_status[claim["status"]] = claim_status.get(claim["status"], 0) + 1
    return _render("plan_detail.html", _ctx(
        request, "plans", "方案详情", f"{customer.name if customer else plan['customer_id']} · {plan['id']}",
        plan=plan,
        customer=customer,
        claims=claims,
        tasks=tasks,
        claim_status=claim_status,
    ))


# ---------------------------------------------------------------------------
# 指南库
# ---------------------------------------------------------------------------
@router.get("/guidelines", response_class=HTMLResponse, summary="指南库")
def guidelines_page(request: Request, db: Session = Depends(get_db)):
    guidelines = kb_service.list_guidelines(db, org_id=_demo_org_id(db))
    total_chunks = sum(item.get("chunk_count") or 0 for item in guidelines)
    return _render("guidelines.html", _ctx(
        request, "guidelines", "指南知识库", "条款级切分 · 向量索引 · 引用可回溯",
        guidelines=guidelines,
        total_chunks=total_chunks,
    ))
