"""intake 业务服务：报告落库、三级人工门禁、看板统计。

三条不变量（面试时一句话就能讲清这个项目的核心卖点）：
1. **AI 与自动化写入的记录只能是 draft / pending**——包括规则抽取的结果；
2. **状态只能单向推进**：uploaded → extracted → reviewing → effective，
   门禁顺序由服务层校验（不靠前端），接口、脚本、定时任务共用同一套规则；
3. **每次不可逆动作都写 audit_log**（谁、何时、改前、改后），这是「引用可溯源」的另一半。
"""
from __future__ import annotations

import datetime as dt
import hashlib
from typing import Any

from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.audit import log_audit
from app.core.config import settings
from app.core.errors import AppError, ErrorCode
from app.core.jobs import get_or_create_job
from app.core.queue import enqueue_report_parse
from app.core.storage import get_storage
from app.models.base import utcnow
from app.models.domain import Customer
from app.models.intake import (
    REPORT_EFFECTIVE,
    REPORT_EXTRACTED,
    REPORT_FAILED,
    REPORT_REVIEWING,
    REPORT_UPLOADED,
    REV_CONFIRMED,
    REV_DRAFT,
    REV_EFFECTIVE,
    REV_SUPERSEDED,
    ExamReport,
    ExamRevision,
    MetricValue,
)
from app.models.ops import JOB_QUEUED, JOB_RUNNING, STAGE_PENDING, Job, JobStage
from app.modules.intake import rules
from app.modules.intake.extractor import load_spec_map
from app.modules.intake.pipeline import AUTO_CUSTOMER_NOTE, MIN_METRICS, parse_report_job

# 门禁1允许人工修的基础信息字段（白名单，防止顺手改掉 org/customer 之类）
ALLOWED_BASIC_PATCH = frozenset({"name", "gender", "birth_date", "report_date", "phone_masked"})
GENDER_VALUES = frozenset({"male", "female", "unknown"})
# 这些失败与「环境/网络/输入」有关，重传同一文件允许就地重跑失败的解析阶段
# （OCR 是网络依赖，抖动概率高于旧的纯本地解析；否则用户会对着「重试」文案反复上传却永远拿到同一份失败记录）
RETRYABLE_ERROR_CODES = frozenset({
    ErrorCode.OCR_UNAVAILABLE,
    ErrorCode.OCR_FAILED,
    ErrorCode.OCR_EMPTY,
    ErrorCode.PARSE_FAILED,
    # 指标不足（EXTRACTION_FAILED）也允许重跑：旧版本流水线（或旧数据）在规则升级后
    # 重传同一文件应当有机会重新抽取，否则用户会永远拿到那份旧失败记录。
    # 次数受 MAX_REPARSE_ATTEMPTS 约束，不会无限重跑。
    ErrorCode.EXTRACTION_FAILED,
})
JOB_DONE_STATUSES = frozenset({"succeeded", "skipped"})


# ---------------------------------------------------------------------------
# 写：上传 + 解析
# ---------------------------------------------------------------------------
def create_report(
    db: Session,
    *,
    org_id: str,
    customer_id: str | None,
    filename: str,
    data: bytes,
    report_date: dt.date | str | None = None,
    source_system: str = "upload",
) -> tuple[ExamReport, Job, bool]:
    """上传报告 → 幂等建单 → 建解析 job（inline 模式同步跑完三段流水线）。

    幂等键用文件 sha256：同一份文件重复上传返回旧报告 + 旧 job（created=False），
    不会重复计模型费，也不会产生两份互相矛盾的修订。
    """
    if not data or not data.strip():
        raise AppError(ErrorCode.VALIDATION_FAILED, "上传文件内容为空")
    sha256 = hashlib.sha256(data).hexdigest()
    # 幂等键必须带 org：报告唯一约束是 (org_id, sha256)，job 的唯一索引却是全局的。
    # 不带 org 时，A 机构传过的文件会让 B 机构复用 A 的 job（并解析 A 的报告），跨机构串数据。
    idempotency_key = f"report:{org_id}:{sha256}"

    existing = _find_report_by_sha(db, org_id, sha256)
    if existing is not None:
        job = db.scalar(select(Job).where(Job.idempotency_key == idempotency_key))
        job = job if job is not None else _find_job(db, existing)
        if settings.task_mode == "celery" and job is not None and job.status == JOB_QUEUED:
            # 上传成功但上次投递失败/消息丢失时，重传同一文件允许补投；任务按 job 认领保持幂等
            enqueue_report_parse(job.id)
            db.expire_all()
        # OCR 是网络依赖，失败概率高于旧的纯本地解析；幂等命中一份 failed 报告时，
        # 如果失败原因是可重试的（未启用 OCR / 调用失败 / 识别为空），就地把失败阶段重跑一遍，
        # 而不是让用户对着「重新上传重试」的文案反复上传却永远拿到同一份失败记录。
        if existing.status == REPORT_FAILED and existing.error_code in RETRYABLE_ERROR_CODES and job is not None:
            # 有上限：OCR 是付费调用，重传同一失败文件不能无限触发重跑（防自己把自己烧爆）
            attempts = max((stage.attempts for stage in _stage_list(job)), default=0)
            if attempts < 1 + settings.max_reparse_attempts:
                if settings.task_mode == "inline":
                    parse_report_job(db, job)
                    db.commit()
                    db.refresh(existing)
                elif settings.task_mode == "celery":
                    reset = db.execute(
                        update(Job)
                        .where(
                            Job.id == job.id,
                            Job.status.notin_([JOB_QUEUED, JOB_RUNNING]),
                        )
                        .values(
                            status=JOB_QUEUED,
                            error_code=None,
                            finished_at=None,
                            started_at=None,
                            message=None,
                        )
                    )
                    if reset.rowcount:
                        db.commit()
                        enqueue_report_parse(job.id)
                        db.expire_all()
            return existing, job, False
        return existing, job, False

    storage = get_storage()
    file_key = storage.save_bytes(data, prefix="reports", filename=filename or "report.pdf")

    try:
        customer = _resolve_customer(db, org_id=org_id, customer_id=customer_id,
                                     sha256=sha256, source_system=source_system)
        report = ExamReport(
            org_id=org_id,
            customer_id=customer.id,
            status=REPORT_UPLOADED,
            file_key=file_key,
            file_sha256=sha256,
            report_date=_coerce_date(report_date),
            source_system=source_system,
            received_at=utcnow(),
        )
        db.add(report)
        db.flush()

        job, _job_created = get_or_create_job(
            db,
            org_id=org_id,
            kind="report_parse",
            idempotency_key=idempotency_key,
            payload={"filename": filename or "report.pdf", "sha256": sha256},
            related_type="exam_report",
            related_id=report.id,
        )
        db.commit()
    except IntegrityError:
        # 并发重复上传：唯一约束兜底，回滚后按幂等语义返回已有报告。
        # 注意 try 必须包住 flush —— 原实现只包了 commit，并发时 flush 先抛 IntegrityError 变成 500。
        db.rollback()
        existing = _find_report_by_sha(db, org_id, sha256)
        if existing is None:  # pragma: no cover - 唯一约束冲突必有对应报告
            raise
        return existing, _find_job(db, existing), False

    if settings.task_mode == "inline":
        # 骨架期同步执行（零依赖、演示即所得）
        parse_report_job(db, job)
    else:
        # celery：落库后投递；投递失败抛 503，report/job 保持 queued 供重传补投
        enqueue_report_parse(job.id)
        # eager 测试/极快 worker 下，请求 session 里可能还缓存 report=uploaded，过期后让详情重新读
        db.expire_all()
    return report, job, True


def _find_report_by_sha(db: Session, org_id: str, sha256: str) -> ExamReport | None:
    return db.scalar(
        select(ExamReport).where(ExamReport.org_id == org_id, ExamReport.file_sha256 == sha256)
    )


def _find_job(db: Session, report: ExamReport) -> Job | None:
    return db.scalar(
        select(Job)
        .where(Job.related_type == "exam_report", Job.related_id == report.id)
        .order_by(Job.created_at.desc())
        .limit(1)
    )


def _ensure_no_active_parse(db: Session, report: ExamReport) -> None:
    """worker 正在解析/排队时，人工不能推进门禁，否则会被 handle_extract 写回 extracted。"""
    job = _find_job(db, report)
    if job is not None and job.status in {JOB_QUEUED, JOB_RUNNING}:
        raise AppError(
            ErrorCode.INVALID_STATE,
            "解析任务正在排队或执行中，请等待完成后再操作",
            409,
        )


def _resolve_customer(db: Session, *, org_id: str, customer_id: str | None,
                      sha256: str, source_system: str) -> Customer:
    """指定了 customer_id 就复用；否则先建占位客户，等 extract 阶段用抽取结果回填。

    为什么先占位：ExamReport.customer_id 是 NOT NULL 外键，而抽取结果要等 PDF 解析后才有，
    顺序上不可能「先抽完再建单」；占位 + 标记（note=AUTO_CUSTOMER_NOTE）保证只有自动创建的
    客户才会被 AI 回填，人工指定/已确认的客户信息绝不会被覆盖。
    """
    if customer_id:
        customer = db.get(Customer, customer_id)
        if customer is None or customer.org_id != org_id:
            raise AppError(ErrorCode.NOT_FOUND, "客户不存在或不属于当前机构", 404)
        return customer
    customer = Customer(
        org_id=org_id,
        name=f"待确认客户-{sha256[:6]}",
        gender="unknown",
        source_system=source_system,
        note=AUTO_CUSTOMER_NOTE,
    )
    db.add(customer)
    db.flush()
    return customer


# ---------------------------------------------------------------------------
# 读：报告详情（含修订、指标、job/stage 进度）
# ---------------------------------------------------------------------------
def get_report_detail(db: Session, report_id: str, *, org_id: str) -> dict[str, Any]:
    report = _get_report(db, report_id, org_id=org_id)
    customer = db.get(Customer, report.customer_id)
    revisions = list(
        db.scalars(
            select(ExamRevision)
            .where(ExamRevision.report_id == report.id)
            .order_by(ExamRevision.rev_no)
        ).all()
    )
    current = revisions[-1] if revisions else None
    job = _find_job(db, report)
    return {
        "report": _report_info(report, customer),
        "revisions": [_revision_info(rev, report.effective_revision_id) for rev in revisions],
        "current_revision": (
            _revision_detail(current, report, customer) if current is not None else None
        ),
        "job": _job_progress(job) if job is not None else None,
    }


# ---------------------------------------------------------------------------
# 门禁1：确认基础信息
# ---------------------------------------------------------------------------
def confirm_basic(db: Session, report_id: str, *, org_id: str, actor_id: str,
                  patch: dict[str, Any] | None) -> ExamRevision:
    """门禁1。只允许「解析成功且指标足够」的 draft 修订进入；确认后修订变 confirmed，报告进入 reviewing。

    两道额外防守（审查发现的漏洞）：
    1. 解析失败的 report 不能被确认——否则 failed 报告会被人工"点"成有效档案；
    2. 指标数少于 MIN_METRICS 的修订不能确认——那是 pipeline 判失败转人工的形态，
       人工应该在「新建报告/补录」流程里处理，而不是硬推门禁。
    """
    report = _get_report(db, report_id, org_id=org_id)
    _ensure_no_active_parse(db, report)
    if report.status == REPORT_FAILED:
        raise AppError(
            ErrorCode.INVALID_STATE,
            "该报告解析失败（可能是扫描件或版式损坏），不能确认基础信息；请重新上传或走人工补录",
        )
    revision = _latest_revision(db, report)
    if revision is None:
        raise AppError(ErrorCode.INVALID_STATE, "报告还没有解析结果，无法确认基础信息")
    if len(revision.metrics) < MIN_METRICS:
        raise AppError(
            ErrorCode.INVALID_STATE,
            f"仅抽取到 {len(revision.metrics)} 项指标（少于 {MIN_METRICS} 项），该报告已按失败转人工，不能确认",
        )
    if revision.status != REV_DRAFT:
        raise AppError(
            ErrorCode.INVALID_STATE,
            f"修订 r{revision.rev_no} 当前状态为 {revision.status}，只有 draft 修订可以确认基础信息",
        )
    patch = dict(patch or {})
    unknown = sorted(set(patch) - ALLOWED_BASIC_PATCH)
    if unknown:
        raise AppError(ErrorCode.VALIDATION_FAILED, f"不支持修改的字段: {unknown}")

    before, after = _apply_basic_patch(db, report, patch)
    now = utcnow()
    # 条件更新（CAS）：两个窗口同时点「确认」时只有一个能成功，避免出现两次确认、两份不同的 confirmed 记录
    updated = db.execute(
        update(ExamRevision)
        .where(ExamRevision.id == revision.id, ExamRevision.status == REV_DRAFT)
        .values(status=REV_CONFIRMED, confirmed_by=actor_id, confirmed_at=now)
    ).rowcount
    if not updated:
        db.rollback()
        raise AppError(ErrorCode.INVALID_STATE, "该修订已被他人确认，请刷新后重试")
    report.status = REPORT_REVIEWING
    log_audit(
        db,
        org_id=report.org_id,
        actor_id=actor_id,
        action="intake.confirm_basic",
        object_type="exam_revision",
        object_id=revision.id,
        before={"revision_status": REV_DRAFT, **before},
        after={"revision_status": REV_CONFIRMED, **after},
    )
    db.commit()
    db.refresh(revision)
    return revision


def _apply_basic_patch(db: Session, report: ExamReport, patch: dict[str, Any]) -> tuple[dict, dict]:
    customer = db.get(Customer, report.customer_id)
    if customer is None:  # pragma: no cover - 外键保证存在
        raise AppError(ErrorCode.NOT_FOUND, "客户档案不存在", 404)
    before = {
        "basic": {"name": customer.name, "gender": customer.gender,
                  "birth_date": _iso(customer.birth_date), "phone_masked": customer.phone_masked},
        "report_date": _iso(report.report_date),
    }
    if "name" in patch:
        name = str(patch["name"] or "").strip()
        if not name or len(name) > 60:
            raise AppError(ErrorCode.VALIDATION_FAILED, "姓名不能为空且不能超过 60 字")
        customer.name = name
    if "gender" in patch:
        gender = str(patch["gender"])
        if gender not in GENDER_VALUES:
            raise AppError(ErrorCode.VALIDATION_FAILED, "性别只能是 male/female/unknown")
        customer.gender = gender
    if "birth_date" in patch:
        customer.birth_date = _coerce_date(patch["birth_date"])
    if "phone_masked" in patch:
        customer.phone_masked = str(patch["phone_masked"])[:30]
    if "report_date" in patch:
        report.report_date = _coerce_date(patch["report_date"])
    after = {
        "basic": {"name": customer.name, "gender": customer.gender,
                  "birth_date": _iso(customer.birth_date), "phone_masked": customer.phone_masked},
        "report_date": _iso(report.report_date),
    }
    return before, after


# ---------------------------------------------------------------------------
# 门禁2：批量采纳 / 纠偏
# ---------------------------------------------------------------------------
def review_metrics(db: Session, report_id: str, *, org_id: str, actor_id: str,
                   items: list[dict[str, Any]]) -> ExamRevision:
    """门禁2。逐项 adopted/corrected；人工改过的值以人工为准并重算 judgment。

    乐观锁：客户端带回 row_version，与库里不一致直接 409——宁可让前端刷新，
    也不能让两个人静默覆盖对方的修改（医疗数据上这是事故级问题）。
    """
    report = _get_report(db, report_id, org_id=org_id)
    _ensure_no_active_parse(db, report)
    revision = _latest_revision(db, report)
    if revision is None:
        raise AppError(ErrorCode.INVALID_STATE, "报告还没有解析结果，无法核对指标")
    if revision.status != REV_CONFIRMED:
        raise AppError(
            ErrorCode.INVALID_STATE,
            "请先完成「确认基础信息」门禁，再核对指标",
        )
    if not items:
        raise AppError(ErrorCode.VALIDATION_FAILED, "items 不能为空")

    specs = load_spec_map(db)
    metrics = {metric.metric_code: metric for metric in revision.metrics}
    for item in items:
        code = str(item.get("metric_code") or "")
        action = str(item.get("action") or "")
        metric = metrics.get(code)
        if metric is None:
            raise AppError(ErrorCode.VALIDATION_FAILED, f"指标 {code} 不在当前修订里")
        submitted = item.get("row_version")
        if submitted is not None and int(submitted) != metric.row_version:
            raise AppError(
                ErrorCode.CONFLICT,
                f"指标 {code} 已被他人修改（当前版本 {metric.row_version}，提交版本 {submitted}），请刷新后重试",
                409,
            )
        before = {"review_status": metric.review_status, "value_num": metric.value_num,
                  "judgment": metric.judgment, "row_version": metric.row_version}
        if action == "adopted":
            metric.review_status = "adopted"
        elif action == "corrected":
            value = item.get("value_num")
            if value is None:
                raise AppError(ErrorCode.VALIDATION_FAILED, f"修正指标 {code} 必须提供 value_num")
            spec = specs.get(code, {})
            ref_low = metric.ref_low if metric.ref_low is not None else spec.get("ref_low")
            ref_high = metric.ref_high if metric.ref_high is not None else spec.get("ref_high")
            metric.value_num = float(value)
            metric.ref_low = ref_low
            metric.ref_high = ref_high
            metric.judgment = rules.judge(float(value), ref_low, ref_high)
            metric.review_status = "corrected"
            # 刻意不改 metric.confidence：那是 AI 的原始置信度，留作质量追溯；
            # 人工修正后「以人工为准」，confidence 不参与任何决策。
        else:
            raise AppError(ErrorCode.VALIDATION_FAILED, f"不支持的 action: {action}")

        metric.reviewed_by = actor_id
        metric.row_version += 1
        log_audit(
            db,
            org_id=report.org_id,
            actor_id=actor_id,
            action=f"intake.metric_{action}",
            object_type="metric_value",
            object_id=metric.id,
            before=before,
            after={"review_status": metric.review_status, "value_num": metric.value_num,
                   "judgment": metric.judgment, "row_version": metric.row_version},
        )

    report.status = REPORT_REVIEWING
    db.commit()
    return revision


# ---------------------------------------------------------------------------
# 门禁3：确认生效（切换 effective 指针）
# ---------------------------------------------------------------------------
def confirm_effective(db: Session, report_id: str, *, org_id: str, actor_id: str) -> ExamRevision:
    """门禁3。全部指标核对完才能生效；旧生效修订置 superseded，并冻结 snapshot_json。

    为什么冻结快照：下游干预方案、审计回放、甚至纠纷复盘都需要知道「当时看到的是哪一版」，
    不能因为后续改指标就悄悄改变已签发内容的含义。
    """
    report = _get_report(db, report_id, org_id=org_id)
    _ensure_no_active_parse(db, report)
    if report.status == REPORT_FAILED:
        raise AppError(
            ErrorCode.INVALID_STATE,
            "该报告解析失败，不能确认生效；请重新上传或走人工补录",
        )
    revision = _latest_revision(db, report)
    if revision is None:
        raise AppError(ErrorCode.INVALID_STATE, "报告还没有解析结果，无法确认生效")
    if len(revision.metrics) < MIN_METRICS:
        raise AppError(
            ErrorCode.INVALID_STATE,
            f"仅抽取到 {len(revision.metrics)} 项指标（少于 {MIN_METRICS} 项），不能确认生效",
        )
    if revision.status != REV_CONFIRMED:
        raise AppError(
            ErrorCode.INVALID_STATE,
            f"修订 r{revision.rev_no} 当前状态为 {revision.status}，请先完成基础信息确认与指标核对",
        )
    pending = [metric.metric_code for metric in revision.metrics if metric.review_status == "pending"]
    if pending:
        raise AppError(
            ErrorCode.INVALID_STATE,
            f"还有 {len(pending)} 项指标未核对（如 {', '.join(pending[:5])}），不能确认生效",
        )

    old_revision_id = report.effective_revision_id
    old_revision = db.get(ExamRevision, old_revision_id) if old_revision_id else None
    snapshot = _build_snapshot(db, report, revision)
    # CAS：两个窗口同时点「确认生效」时只有一个能成功，否则会切两次指针、写两条 audit
    updated = db.execute(
        update(ExamRevision)
        .where(ExamRevision.id == revision.id, ExamRevision.status == REV_CONFIRMED)
        .values(status=REV_EFFECTIVE, snapshot_json=snapshot)
    ).rowcount
    if not updated:
        db.rollback()
        raise AppError(ErrorCode.INVALID_STATE, "该修订已被他人确认生效，请刷新后重试")

    if old_revision is not None and old_revision.id != revision.id:
        old_revision.status = REV_SUPERSEDED

    report.effective_revision_id = revision.id
    report.status = REPORT_EFFECTIVE
    log_audit(
        db,
        org_id=report.org_id,
        actor_id=actor_id,
        action="intake.confirm_effective",
        object_type="exam_revision",
        object_id=revision.id,
        before={"effective_revision_id": old_revision_id,
                "old_revision_status": old_revision.status if old_revision else None},
        after={"effective_revision_id": revision.id, "revision_status": REV_EFFECTIVE,
               "rev_no": revision.rev_no, "snapshot_frozen": True},
    )
    db.commit()
    db.refresh(revision)
    return revision


# ---------------------------------------------------------------------------
# 看板
# ---------------------------------------------------------------------------
def metrics_summary(db: Session, org_id: str) -> dict[str, Any]:
    """指标异常分布 / 采纳率 / 低置信度待审数。骨架期在 Python 里聚合（数据量小、可读性高）。"""
    reports = list(db.scalars(select(ExamReport).where(ExamReport.org_id == org_id)).all())
    report_ids = [report.id for report in reports]
    revisions = (
        list(db.scalars(select(ExamRevision).where(ExamRevision.report_id.in_(report_ids))).all())
        if report_ids else []
    )
    revision_ids = [revision.id for revision in revisions]
    metrics = (
        list(db.scalars(select(MetricValue).where(MetricValue.revision_id.in_(revision_ids))).all())
        if revision_ids else []
    )

    judgment_counts = {"normal": 0, "high": 0, "low": 0, "unknown": 0}
    review_counts = {"pending": 0, "adopted": 0, "corrected": 0}
    low_confidence_pending = 0
    abnormal_counter: dict[str, dict[str, Any]] = {}
    for metric in metrics:
        judgment_counts[metric.judgment] = judgment_counts.get(metric.judgment, 0) + 1
        review_counts[metric.review_status] = review_counts.get(metric.review_status, 0) + 1
        if metric.review_status == "pending" and metric.confidence < 0.6:
            low_confidence_pending += 1
        if metric.judgment in ("high", "low"):
            bucket = abnormal_counter.setdefault(
                metric.metric_code,
                {"metric_code": metric.metric_code, "name_cn": metric.name_cn, "count": 0},
            )
            bucket["count"] += 1

    reviewed = review_counts["adopted"] + review_counts["corrected"]
    total = len(metrics)
    revision_status_counts: dict[str, int] = {}
    for revision in revisions:
        revision_status_counts[revision.status] = revision_status_counts.get(revision.status, 0) + 1

    return {
        "reports": {
            "total": len(reports),
            "effective": sum(1 for report in reports if report.status == REPORT_EFFECTIVE),
            "reviewing": sum(1 for report in reports if report.status == REPORT_REVIEWING),
            "failed": sum(1 for report in reports if report.status == REPORT_FAILED),
        },
        "revisions": {"total": len(revisions), "by_status": revision_status_counts},
        "metrics": {
            "total": total,
            "pending_review": review_counts["pending"],
            "adopted": review_counts["adopted"],
            "corrected": review_counts["corrected"],
            "adoption_rate": round(reviewed / total, 4) if total else 0.0,
            "low_confidence_pending": low_confidence_pending,
        },
        "judgment": judgment_counts,
        "top_abnormal": sorted(abnormal_counter.values(), key=lambda row: row["count"], reverse=True)[:5],
    }


# ---------------------------------------------------------------------------
# 内部工具
# ---------------------------------------------------------------------------
def _get_report(db: Session, report_id: str, *, org_id: str) -> ExamReport:
    report = db.get(ExamReport, report_id)
    if report is None or report.org_id != org_id:
        # 跨机构与不存在返回同一形状：不泄露「这个 id 存在」
        raise AppError(ErrorCode.NOT_FOUND, f"报告不存在: {report_id}", 404)
    return report


def _latest_revision(db: Session, report: ExamReport) -> ExamRevision | None:
    return db.scalar(
        select(ExamRevision)
        .where(ExamRevision.report_id == report.id)
        .order_by(ExamRevision.rev_no.desc())
        .limit(1)
    )


def _coerce_date(value: dt.date | dt.datetime | str | None) -> dt.date | None:
    if value is None or value == "":
        return None
    if isinstance(value, dt.datetime):
        return value.date()
    if isinstance(value, dt.date):
        return value
    parsed = rules.parse_date(str(value))
    if parsed is None:
        raise AppError(ErrorCode.VALIDATION_FAILED, f"日期格式无法识别: {value}")
    return parsed


def _iso(value: dt.date | dt.datetime | None) -> str | None:
    return value.isoformat() if value is not None else None


def _report_info(report: ExamReport, customer: Customer | None) -> dict[str, Any]:
    return {
        "id": report.id,
        "customer_id": report.customer_id,
        "customer_name": customer.name if customer is not None else "",
        "status": report.status,
        "report_date": report.report_date,
        "source_system": report.source_system,
        "file_sha256": report.file_sha256,
        "page_count": report.page_count,
        "effective_revision_id": report.effective_revision_id,
        "error_code": report.error_code,
        "received_at": report.received_at,
        "created_at": report.created_at,
    }


def _revision_info(revision: ExamRevision, effective_revision_id: str | None) -> dict[str, Any]:
    return {
        "id": revision.id,
        "rev_no": revision.rev_no,
        "status": revision.status,
        "created_by": revision.created_by,
        "confirmed_by": revision.confirmed_by,
        "confirmed_at": revision.confirmed_at,
        "extractor_version": revision.extractor_version,
        "metric_count": len(revision.metrics),
        "is_effective": revision.id == effective_revision_id,
    }


def _revision_detail(revision: ExamRevision, report: ExamReport,
                     customer: Customer | None) -> dict[str, Any]:
    confirmed = revision.status in (REV_CONFIRMED, REV_EFFECTIVE)
    basic_found = 0
    if customer is not None:
        basic_found += 1 if customer.name and not customer.name.startswith("待确认客户") else 0
        basic_found += 1 if customer.gender != "unknown" else 0
        basic_found += 1 if customer.birth_date is not None else 0
    basic_found += 1 if report.report_date is not None else 0
    return {
        **_revision_info(revision, report.effective_revision_id),
        "basic": {
            "name": customer.name if customer is not None else None,
            "gender": customer.gender if customer is not None else "unknown",
            "birth_date": customer.birth_date if customer is not None else None,
            "report_date": report.report_date,
            "phone_masked": customer.phone_masked if customer is not None else None,
            # 人工确认过的基础信息按 1.0 计；draft 阶段按识别到的字段比例给分
            "confidence": 1.0 if confirmed else round(basic_found / 4, 2),
        },
        "metrics": [
            {
                "metric_code": metric.metric_code,
                "name_cn": metric.name_cn,
                "value_num": metric.value_num,
                "unit": metric.unit,
                "ref_low": metric.ref_low,
                "ref_high": metric.ref_high,
                "judgment": metric.judgment,
                "review_status": metric.review_status,
                "confidence": metric.confidence,
                "source_quote": metric.source_quote,
                "page_no": metric.page_no,
                "row_version": metric.row_version,
                "reviewed_by": metric.reviewed_by,
            }
            for metric in revision.metrics
        ],
        "doctor_notes": [
            {"text": note.text, "page_no": note.page_no, "confirmed": note.confirmed}
            for note in revision.doctor_notes
        ],
    }


def _job_progress(job: Job) -> dict[str, Any]:
    stages = _stage_list(job)
    done = sum(1 for stage in stages if stage.status in JOB_DONE_STATUSES)
    return {
        "id": job.id,
        "kind": job.kind,
        "status": job.status,
        "error_code": job.error_code,
        "progress": round(done / len(stages), 4) if stages else 0.0,
        "stages": [
            {
                "name": stage.name,
                "seq": stage.seq,
                "status": stage.status,
                "attempts": stage.attempts,
                "error_code": stage.error_code,
                "checkpoint": stage.checkpoint_json or {},
            }
            for stage in stages
        ],
    }


def _stage_list(job: Job) -> list[JobStage]:
    """job.stages 关系已按 seq 排序；单独抽出来便于测试替换。"""
    return list(job.stages)


def _build_snapshot(db: Session, report: ExamReport, revision: ExamRevision) -> dict[str, Any]:
    customer = db.get(Customer, report.customer_id)
    specs = load_spec_map(db)
    by_code = {metric.metric_code: metric for metric in revision.metrics}
    metric_rows: list[dict[str, Any]] = []
    for code, spec in specs.items():
        metric = by_code.get(code)
        if metric is None:
            # 字典里有但本次报告没抽到：显式记 missing，而不是让下游以为「正常」
            metric_rows.append({
                "metric_code": code,
                "name_cn": spec.get("name_cn", ""),
                "value_num": None,
                "unit": spec.get("unit", ""),
                "ref_low": spec.get("ref_low"),
                "ref_high": spec.get("ref_high"),
                "judgment": "missing",
                "review_status": "missing",
                "confidence": 0.0,
            })
            continue
        metric_rows.append({
            "metric_code": metric.metric_code,
            "name_cn": metric.name_cn,
            "value_num": metric.value_num,
            "unit": metric.unit,
            "ref_low": metric.ref_low,
            "ref_high": metric.ref_high,
            "judgment": metric.judgment,
            "review_status": metric.review_status,
            "confidence": metric.confidence,
        })
    confirmed_at = revision.confirmed_at or utcnow()
    return {
        # 版本号：rev_no 是业务版本，revision_id 是技术主键，两个都存，排查时不用 join
        "revision_id": revision.id,
        "rev_no": revision.rev_no,
        "status": REV_EFFECTIVE,
        "extractor_version": revision.extractor_version,
        "confirmed_by": revision.confirmed_by,
        "confirmed_at": confirmed_at.isoformat(),
        "basic": {
            "name": customer.name if customer is not None else "",
            "gender": customer.gender if customer is not None else "unknown",
            "birth_date": _iso(customer.birth_date) if customer is not None else None,
            "report_date": _iso(report.report_date),
            "phone_masked": customer.phone_masked if customer is not None else None,
        },
        "metrics": metric_rows,
        "doctor_notes": [
            {"text": note.text, "page_no": note.page_no, "confirmed": note.confirmed}
            for note in revision.doctor_notes
        ],
    }


__all__ = [
    "ALLOWED_BASIC_PATCH",
    "create_report",
    "get_report_detail",
    "confirm_basic",
    "review_metrics",
    "confirm_effective",
    "metrics_summary",
    "list_reports",
    "reparse_report",
    "open_original",
]

# ---------------------------------------------------------------------------
# 原件只读（核对页左侧 PDF.js 的输入）
# ---------------------------------------------------------------------------
def open_original(db: Session, report_id: str, *, org_id: str,
                  actor_id: str = "") -> tuple[bytes, str]:
    """读回原件 PDF：本机构可看，跨机构 404；每次查看写审计（谁在什么时候看了哪份原件）。

    不返回原始文件名（可能含客户姓名），统一用 report_id.pdf，避免文件名泄漏 PII。
    """
    report = db.get(ExamReport, report_id)
    if report is None:
        raise AppError(ErrorCode.NOT_FOUND, f"报告不存在: {report_id}", 404)
    if report.org_id != org_id:
        # 越权尝试也留痕：谁尝试看了哪份别家原件（security event），但绝不返回内容
        log_audit(
            db,
            org_id=org_id,
            actor_id=actor_id,
            action="intake.view_original_denied",
            object_type="exam_report",
            object_id=report.id,
            after={"reason": "org_mismatch"},
        )
        db.commit()
        raise AppError(ErrorCode.NOT_FOUND, f"报告不存在: {report_id}", 404)
    try:
        data = get_storage().read_bytes(report.file_key)
    except FileNotFoundError as exc:
        raise AppError(ErrorCode.NOT_FOUND, "原件不存在或已丢失，请重新上传", 404) from exc
    except Exception as exc:  # noqa: BLE001 - 对象存储 403/网络错误不能谎报成"原件丢失"
        raise AppError(
            ErrorCode.STORAGE_UNAVAILABLE,
            "原件存储暂时不可用，请稍后重试或联系管理员",
            503,
        ) from exc
    log_audit(
        db,
        org_id=report.org_id,
        actor_id=actor_id,
        action="intake.view_original",
        object_type="exam_report",
        object_id=report.id,
        after={"bytes": len(data)},
    )
    db.commit()
    return data, f"{report.id}.pdf"


# ---------------------------------------------------------------------------
# SPA 列表 / 重解析（只读聚合 + 失败重试入口）
# ---------------------------------------------------------------------------
def list_reports(db: Session, *, org_id: str, status: str | None = None, limit: int = 200) -> list[dict[str, Any]]:
    """报告列表（按创建时间倒序）。给 Vue 表格用，避免前端逐条打详情。"""
    stmt = (
        select(ExamReport, Customer)
        .join(Customer, Customer.id == ExamReport.customer_id)
        .where(ExamReport.org_id == org_id)
        .order_by(ExamReport.created_at.desc())
        .limit(limit)
    )
    if status:
        stmt = stmt.where(ExamReport.status == status)
    rows = db.execute(stmt).all()
    if not rows:
        return []

    report_ids = [report.id for report, _customer in rows]
    # 一次取全修订，避免每条报告再查一次（列表页是首屏，N+1 很明显）
    revisions = db.scalars(
        select(ExamRevision).where(ExamRevision.report_id.in_(report_ids)).order_by(ExamRevision.rev_no)
    ).all()
    latest: dict[str, ExamRevision] = {}
    for revision in revisions:
        latest[revision.report_id] = revision  # 升序，最后一条就是最新修订
    metric_rows = db.execute(
        select(MetricValue.revision_id, MetricValue.review_status)
        .where(MetricValue.revision_id.in_([rev.id for rev in latest.values()]))
    ).all() if latest else []
    metric_count: dict[str, int] = {}
    pending_count: dict[str, int] = {}
    for revision_id, review_status in metric_rows:
        metric_count[revision_id] = metric_count.get(revision_id, 0) + 1
        if review_status == "pending":
            pending_count[revision_id] = pending_count.get(revision_id, 0) + 1

    items: list[dict[str, Any]] = []
    for report, customer in rows:
        revision = latest.get(report.id)
        items.append({
            "id": report.id,
            "customer_name": customer.name,
            "report_date": _iso(report.report_date),
            "status": report.status,
            "error_code": report.error_code,
            "page_count": report.page_count,
            "metric_count": metric_count.get(revision.id, 0) if revision else 0,
            "pending_review": pending_count.get(revision.id, 0) if revision else 0,
            "revision_id": revision.id if revision else None,
            "revision_status": revision.status if revision else None,
            "created_at": report.created_at.isoformat() if report.created_at else None,
        })
    return items


def reparse_report(db: Session, report_id: str, *, org_id: str,
                    actor_id: str = "usr_reparse") -> dict[str, Any]:
    """门禁之外的重试入口：只允许「解析失败且错误码可重试」的报告重跑一次解析。

    这是 OCR 接入后补的：OCR 是网络依赖，失败后如果只能靠「重新上传同一文件」，
    用户会给同一个 sha 反复撞幂等，永远拿不到新结果。次数上限用 job 的 stage.attempts。
    """
    report = _get_report(db, report_id, org_id=org_id)
    job = _find_job(db, report)
    if job is None:
        raise AppError(ErrorCode.INVALID_STATE, "该报告没有解析任务，无法重新解析")
    if settings.task_mode == "celery" and job.status in {JOB_QUEUED, JOB_RUNNING}:
        raise AppError(
            ErrorCode.INVALID_STATE,
            "解析任务正在排队或执行中，请等待完成后再重试",
            409,
        )
    revision = _latest_revision(db, report)
    attempts = max((stage.attempts for stage in _stage_list(job)), default=0)
    if attempts >= 1 + settings.max_reparse_attempts:
        raise AppError(
            ErrorCode.INVALID_STATE,
            f"重新解析次数已达上限（{settings.max_reparse_attempts} 次），请转人工录入",
        )
    if report.status == REPORT_FAILED:
        if report.error_code not in RETRYABLE_ERROR_CODES:
            raise AppError(
                ErrorCode.INVALID_STATE,
                f"错误码 {report.error_code} 不支持自动重试，请转人工录入或联系管理员",
            )
    elif report.status == REPORT_EXTRACTED and revision is not None and revision.status == REV_DRAFT:
        # 旧规则/旧数据补救：早期版本抽不到竖排基础信息，但报告本身「解析成功」，
        # 用户重传同一文件只会命中 sha 幂等拿到旧记录。这里允许把 job 阶段重置为 pending 完整重跑。
        for stage in _stage_list(job):
            stage.status = STAGE_PENDING
            stage.checkpoint_json = None
            stage.error_code = None
        db.commit()
    else:
        raise AppError(
            ErrorCode.INVALID_STATE,
            f"只有解析失败、或尚未确认的已抽取报告支持重新解析（当前状态 {report.status}）",
        )
    before_audit = {
        "status": report.status,
        "error_code": report.error_code,
        "attempts": attempts,
    }
    if settings.task_mode == "celery":
        job_status_before = job.status
        job_error_before = job.error_code
        reset = db.execute(
            update(Job)
            .where(
                Job.id == job.id,
                Job.status.notin_([JOB_QUEUED, JOB_RUNNING]),
            )
            .values(
                status=JOB_QUEUED,
                error_code=None,
                finished_at=None,
                started_at=None,
                message=None,
            )
        )
        if reset.rowcount == 0:
            db.rollback()
            raise AppError(
                ErrorCode.INVALID_STATE,
                "解析任务正在排队或执行中，请等待完成后再重试",
                409,
            )
        db.commit()
        # 先投递成功再写审计：投递失败时不能留下「已重解析/已排队」的成功痕迹
        try:
            enqueue_report_parse(job.id)
        except Exception:
            # 恢复原状态，避免 job 卡在 queued 后既不能重解析、又没有消息可消费
            db.execute(
                update(Job)
                .where(Job.id == job.id, Job.status == JOB_QUEUED)
                .values(status=job_status_before, error_code=job_error_before)
            )
            db.commit()
            raise
        log_audit(
            db,
            org_id=report.org_id,
            actor_id=actor_id,
            action="intake.reparse",
            object_type="exam_report",
            object_id=report.id,
            before=before_audit,
            after={"reparsed": True, "queued": True},
        )
        db.commit()
        db.expire_all()
    else:
        log_audit(
            db,
            org_id=report.org_id,
            actor_id=actor_id,
            action="intake.reparse",
            object_type="exam_report",
            object_id=report.id,
            before=before_audit,
            after={"reparsed": True, "queued": False},
        )
        db.commit()
        parse_report_job(db, job)
        db.commit()
    db.refresh(report)
    return get_report_detail(db, report.id, org_id=org_id)