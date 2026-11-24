"""报告解析流水线：parse_pdf → ocr → extract → validate，全部走 job/stage 骨架。

为什么拆三段而不是一个大函数：
- 每段产物落 checkpoint（页数/原始文本 key/修订 id），断点续跑时不必重复解 PDF、重复调模型；
- 失败定位到阶段：PDF 坏了是 parse_pdf，模型/规则抽不出东西是 extract/validate，
  运维看 job_stage.error_code 就知道该找谁；
- 与 kb/plan 的流水线复用同一套 get_or_create_job / ensure_stages / run_stages，约定统一。

幂等键在 service 建 job 时给（report:<sha256>），所以重复上传不会重复解析。
"""
from __future__ import annotations

import json

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.audit import log_audit
from app.core.config import settings
from app.core.errors import AppError, ErrorCode
from app.core.jobs import ensure_stages, run_stages
from app.core.trace import record_trace
from app.core.storage import get_storage
from app.llm.base import LLMResult
from app.models.domain import Customer
from app.models.intake import (
    REPORT_EXTRACTED,
    REPORT_FAILED,
    REPORT_PARSING,
    REV_DRAFT,
    DoctorNote,
    ExamReport,
    ExamRevision,
    MetricValue,
)
from app.models.ops import Job, JobStage
from app.modules.intake import rules
from app.modules.intake.extractor import extract_from_text, load_spec_map
from app.modules.intake.ocr import get_ocr
from app.modules.intake.pdf import extract_pages, extract_text_pages

STAGE_NAMES = ["parse_pdf", "ocr", "extract", "validate"]

# 抽取结果至少要覆盖这么多项才算「解析成功」；否则转人工。
# 5 是演示口径下的经验值：一份常规体检报告至少含血常规/血脂/血糖中的 5 项，
# 少于 5 项基本说明 PDF 排版或文本层有问题，继续自动生成方案的风险大于收益。
MIN_METRICS = 5
# 低于该置信度的指标会被计入「待人工核对」统计（review_status 本来就都是 pending）
LOW_CONFIDENCE = 0.6

# 自动创建的客户占位标记：只有占位客户才允许用抽取结果回填姓名/性别/生日
AUTO_CUSTOMER_NOTE = "auto:from_report"


def parse_report_job(db: Session, job: Job) -> None:
    """执行解析任务的三个阶段；任何阶段异常都会把 job/report 落成 failed 后继续抛出。"""
    report = db.get(ExamReport, job.related_id) if job.related_id else None
    if report is None:
        raise AppError(ErrorCode.NOT_FOUND, "解析任务关联的报告不存在", 404)

    ensure_stages(db, job, STAGE_NAMES)
    db.commit()

    def handle_parse_pdf(job: Job, stage: JobStage) -> dict:
        report.status = REPORT_PARSING
        storage = get_storage()
        data = storage.read_bytes(report.file_key)
        # 这一步只解 PDF 结构，不做 OCR（OCR 是下一阶段的事，失败能分开定位）
        pages = extract_text_pages(data)
        # 原始文本落存储而不是塞 checkpoint：checkpoint 会被接口读出来展示，塞全文太大
        raw_key = storage.save_bytes(
            json.dumps(
                {"pages": [{"page_no": p.page_no, "text": p.text, "source": p.source} for p in pages]},
                ensure_ascii=False,
            ).encode("utf-8"),
            prefix="rawtext",
            filename=f"{report.id}.json",
        )
        report.page_count = len(pages)
        report.raw_text_key = raw_key
        blank_pages = [p.page_no for p in pages if not p.text.strip()]
        return {"pages": len(pages), "raw_text_key": raw_key, "blank_pages": blank_pages}

    def handle_ocr(job: Job, stage: JobStage) -> dict:
        """对没有文本层的页做 OCR；全是文本页时直接跳过（零模型调用）。

        为什么成功后要把 rawtext 重新写一遍、而不是就地改文件：
        存储是内容寻址/不可变风格，重写一个新 key 更安全；extract 阶段读 checkpoint 里的新 key。
        """
        parse_stage = db.scalar(
            select(JobStage).where(JobStage.job_id == job.id, JobStage.name == "parse_pdf")
        )
        parse_checkpoint = (parse_stage.checkpoint_json or {}) if parse_stage else {}
        blank_pages = list(parse_checkpoint.get("blank_pages") or [])
        if not blank_pages:
            return {"ocr_pages": 0, "skipped": True}

        ocr = get_ocr()
        if ocr is None:
            raise AppError(
                ErrorCode.OCR_UNAVAILABLE,
                "这份报告是扫描件（没有文本层），当前未启用 OCR；请配置 DASHSCOPE_API_KEY 后重试，或转人工录入",
                422,
            )
        storage = get_storage()
        data = storage.read_bytes(report.file_key)
        try:
            pages = extract_pages(data, ocr=ocr)  # 只把空白页渲染成图送去识别
        except AppError as exc:
            # 失败也要记账：OCR 是付费调用，已经发生的消耗不能因为失败就从成本看板消失。
            usage = getattr(ocr, "last_usage", None) or {}
            record_trace(
                db,
                LLMResult(
                    text="",
                    provider=getattr(ocr, "provider", "ocr"),
                    model=getattr(ocr, "model", ""),
                    input_tokens=int(usage.get("tokens") or 0),
                    output_tokens=0,
                    cost_cny=round(float(usage.get("cost_cny") or 0.0), 6),
                    latency_ms=int(usage.get("latency_ms") or 0),
                ),
                task_type="ocr_page",
                org_id=job.org_id,
                related_type="exam_report",
                related_id=report.id,
                status="error",
                error_code=getattr(exc, "code", ErrorCode.OCR_FAILED),
            )
            # 先提交 trace 再抛出：run_stages 的失败路径会 rollback，未提交的 trace 会被一起回滚掉，
            # 那样「失败的 OCR 调用」就悄悄不计账了。
            try:
                db.commit()
            except Exception:  # noqa: BLE001 - 记账失败不能掩盖原始 OCR 异常
                db.rollback()
            raise
        raw_key = storage.save_bytes(
            json.dumps(
                {"pages": [{"page_no": p.page_no, "text": p.text, "source": p.source} for p in pages]},
                ensure_ascii=False,
            ).encode("utf-8"),
            prefix="rawtext",
            filename=f"{report.id}.json",
        )
        report.page_count = len(pages)
        report.raw_text_key = raw_key
        if parse_stage is not None:
            # 同步 checkpoint 里的 raw_text_key：否则任何直接读 parse checkpoint 的消费方会拿到 OCR 前的旧文本
            parse_stage.checkpoint_json = {
                **(parse_stage.checkpoint_json or {}),
                "raw_text_key": raw_key,
                "pages": len(pages),
            }

        # 每页一条 ai_trace：成本按 provider 给的用量；fake/拿不到用量时按配置单价保守估算，
        # 宁可低估也不编数字（真实成本以 tokens 为准）。
        usage = getattr(ocr, "last_usage", None) or {}
        page_count = len(blank_pages)
        total_cost = float(usage.get("cost_cny") or 0.0) or page_count * settings.ocr_price_per_page
        total_tokens = int(usage.get("tokens") or 0)
        total_latency = int(usage.get("latency_ms") or 0)
        for page_no in blank_pages:
            record_trace(
                db,
                LLMResult(
                    text="",
                    provider=getattr(ocr, "provider", "ocr"),
                    model=getattr(ocr, "model", ""),
                    input_tokens=total_tokens // max(page_count, 1),
                    output_tokens=0,
                    cost_cny=round(total_cost / max(page_count, 1), 6),
                    latency_ms=total_latency // max(page_count, 1),
                ),
                task_type="ocr_page",
                org_id=job.org_id,
                related_type="exam_report",
                related_id=report.id,
            )
        return {
            "ocr_pages": page_count,
            "ocr_chars": sum(len(p.text) for p in pages if p.source == "ocr"),
            "provider": getattr(ocr, "provider", ""),
            "model": getattr(ocr, "model", ""),
        }

    def handle_extract(job: Job, stage: JobStage) -> dict:
        # 断点续跑：读上一步 parse_pdf 的 checkpoint，而不是重新解一遍 PDF
        parse_stage = db.scalar(
            select(JobStage).where(JobStage.job_id == job.id, JobStage.name == "parse_pdf")
        )
        pages = _load_pages(report, parse_stage)
        draft = extract_from_text(pages, db=db, org_id=job.org_id, related_id=report.id)
        _drop_previous_attempt(db, report, job)

        specs = load_spec_map(db)
        revision = ExamRevision(
            report_id=report.id,
            rev_no=_next_rev_no(db, report),
            status=REV_DRAFT,
            created_by="ai:extractor",
            extractor_version="rule-v1+llm-fallback" if draft.llm_used else "rule-v1",
            note=f"job:{job.id}",  # 重跑同一 job 时据此清理上一次的半成品
        )
        db.add(revision)
        db.flush()

        low_confidence = 0
        for item in draft.metrics:
            spec = specs.get(item.metric_code, {})
            ref_low = item.ref_low if item.ref_low is not None else spec.get("ref_low")
            ref_high = item.ref_high if item.ref_high is not None else spec.get("ref_high")
            db.add(
                MetricValue(
                    revision_id=revision.id,
                    metric_code=item.metric_code,
                    name_cn=item.name_cn or str(spec.get("name_cn") or ""),
                    value_num=item.value_num,
                    unit=item.unit or str(spec.get("unit") or ""),
                    ref_low=ref_low,
                    ref_high=ref_high,
                    judgment=rules.judge(item.value_num, ref_low, ref_high),
                    source_quote=item.source_quote,
                    page_no=item.page_no,
                    confidence=item.confidence,
                    # AI 产出只能是 pending，人工门禁才允许改成 adopted/corrected
                    review_status="pending",
                    row_version=1,
                )
            )
            if item.confidence < LOW_CONFIDENCE:
                low_confidence += 1

        for text in draft.doctor_notes:
            db.add(DoctorNote(revision_id=revision.id, text=text, page_no=None, confirmed=False))

        _sync_customer_from_draft(db, report, draft)
        report.status = REPORT_EXTRACTED
        return {
            "revision_id": revision.id,
            "metric_count": len(draft.metrics),
            "low_confidence": low_confidence,
            "llm_used": draft.llm_used,
            "trace_error": draft.trace_error,
            "metric_codes": [item.metric_code for item in draft.metrics],
        }

    def handle_validate(job: Job, stage: JobStage) -> dict:
        # 上一步的产物在 extract 阶段的 checkpoint 里（每个阶段有自己的 checkpoint 行）
        extract_stage = db.scalar(
            select(JobStage).where(JobStage.job_id == job.id, JobStage.name == "extract")
        )
        checkpoint = (extract_stage.checkpoint_json or {}) if extract_stage else {}
        revision_id = checkpoint.get("revision_id")
        if not revision_id:
            raise AppError(ErrorCode.EXTRACTION_FAILED, "缺少抽取阶段产物（revision_id），无法校验")
        revision = db.get(ExamRevision, revision_id)
        if revision is None:
            raise AppError(ErrorCode.EXTRACTION_FAILED, "抽取阶段产物已丢失，请重跑解析")
        metrics = list(revision.metrics)
        if len(metrics) < MIN_METRICS:
            # 真实业务里这就是「解析失败转人工」的信号，而不是硬着头皮出方案
            raise AppError(
                ErrorCode.EXTRACTION_FAILED,
                f"仅抽取到 {len(metrics)} 项指标（少于 {MIN_METRICS} 项），已转人工处理",
                422,
            )
        spec_map = load_spec_map(db)
        present = {metric.metric_code for metric in metrics}
        low_codes = [m.metric_code for m in metrics if m.confidence < LOW_CONFIDENCE]
        return {
            "metric_count": len(metrics),
            "low_confidence": len(low_codes),
            "low_confidence_codes": low_codes,
            "missing_codes": [code for code in spec_map if code not in present],
            "review_pending": sum(1 for m in metrics if m.review_status == "pending"),
        }

    try:
        run_stages(
            db,
            job,
            {
                "parse_pdf": handle_parse_pdf,
                "ocr": handle_ocr,
                "extract": handle_extract,
                "validate": handle_validate,
            },
        )
    except Exception as exc:  # noqa: BLE001 - 失败要落到报告上，方便前台直接看到原因
        try:
            report.status = REPORT_FAILED
            report.error_code = getattr(exc, "code", ErrorCode.JOB_FAILED)
            db.commit()
        except Exception:  # pragma: no cover - 会话已坏时至少不影响异常向上抛
            db.rollback()
        raise


def _load_pages(report: ExamReport, parse_stage: JobStage | None) -> list[str]:
    """读解析后的页文本。

    优先用 report.raw_text_key：parse_pdf 写一次、ocr 阶段合并识别文本后会重写这个 key，
    报告上的字段永远指向「最新一版原文」；checkpoint 只在报告字段缺失时兜底
    （比如手工补录过程序数据）。早期版本优先读 checkpoint，导致 OCR 合并后的文本
    被旧 checkpoint 覆盖、extract 只看到空页（T5 修复）。
    """
    key = report.raw_text_key or (
        (parse_stage.checkpoint_json or {}).get("raw_text_key") if parse_stage else None
    )
    if not key:
        raise AppError(ErrorCode.EXTRACTION_FAILED, "找不到解析后的原始文本，请重跑解析")
    raw = json.loads(get_storage().read_bytes(key).decode("utf-8"))
    pages = sorted(raw.get("pages", []), key=lambda page: page["page_no"])
    return [page["text"] for page in pages]


def _previous_attempt_revisions(db: Session, report: ExamReport, job: Job) -> list[ExamRevision]:
    marker = f"job:{job.id}"
    return list(
        db.scalars(
            select(ExamRevision).where(
                ExamRevision.report_id == report.id,
                ExamRevision.note == marker,
            )
        ).all()
    )


def _drop_previous_attempt(db: Session, report: ExamReport, job: Job) -> None:
    """同一 job 重跑 extract 时清掉上一次的半成品，避免 (report, rev_no) 唯一约束冲突。"""
    for revision in _previous_attempt_revisions(db, report, job):
        if revision.status != REV_DRAFT:
            continue
        db.delete(revision)
    db.flush()


def _next_rev_no(db: Session, report: ExamReport) -> int:
    current = db.scalar(
        select(func.max(ExamRevision.rev_no)).where(ExamRevision.report_id == report.id)
    )
    return int(current or 0) + 1


def _sync_customer_from_draft(db: Session, report: ExamReport, draft) -> None:
    """自动创建的占位客户才用抽取结果回填；人工指定/已确认的客户信息绝不被 AI 覆盖。

    同名合并：每次上传都会先建一个占位客户（报告要 NOT NULL 外键），抽取出姓名后
    如果本机构已有同名的「自动客户」，把这份报告改挂到老客户上并删掉多余占位客户。
    没有这一步，同一客户多次体检会散成多个客户，复评（同一客户两次生效修订）永远没有数据。
    """
    customer = db.get(Customer, report.customer_id)
    if customer is None or customer.note != AUTO_CUSTOMER_NOTE:
        if report.report_date is None and draft.basic.report_date is not None:
            report.report_date = draft.basic.report_date
        return

    name = (draft.basic.name or "").strip()
    if name:
        candidates = db.scalars(
            select(Customer)
            .where(
                Customer.org_id == customer.org_id,
                Customer.note == AUTO_CUSTOMER_NOTE,
                Customer.name == name,
                Customer.id != customer.id,
            )
            .order_by(Customer.created_at.asc())
        ).all()
        target = None
        for candidate in candidates:
            # 同名不一定同人：本次抽到了出生日期时，必须与老客户完全一致才合并；
            # 老客户生日为空（占位/旧数据）也不合并——宁可多一份档案，也不把两个人的体检混在一起。
            if draft.basic.birth_date is not None and candidate.birth_date != draft.basic.birth_date:
                continue
            target = candidate
            break
        if target is not None:
            placeholder_id = customer.id
            report.customer_id = target.id
            log_audit(
                db,
                org_id=customer.org_id,
                actor_id=None,
                action="intake.customer_merge",
                object_type="customer",
                object_id=target.id,
                before={"placeholder_id": placeholder_id, "report_id": report.id},
                after={"report_id": report.id, "name": name},
            )
            # 只有当前占位客户确实没有别的报告时才删，避免误删客户档案
            other_reports = db.scalar(
                select(func.count()).select_from(ExamReport).where(
                    ExamReport.customer_id == customer.id, ExamReport.id != report.id
                )
            )
            if not other_reports:
                db.delete(customer)
            customer = target

    if name and name != customer.name:
        customer.name = name
    if draft.basic.gender != "unknown":
        customer.gender = draft.basic.gender
    if draft.basic.birth_date is not None:
        customer.birth_date = draft.basic.birth_date
    if report.report_date is None and draft.basic.report_date is not None:
        report.report_date = draft.basic.report_date


__all__ = [
    "STAGE_NAMES",
    "MIN_METRICS",
    "LOW_CONFIDENCE",
    "AUTO_CUSTOMER_NOTE",
    "parse_report_job",
]
