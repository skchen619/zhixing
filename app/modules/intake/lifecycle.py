"""intake 写路径：创建/删除/重解析报告。"""

from __future__ import annotations

import datetime as dt
import hashlib
import logging
from typing import Any

from sqlalchemy import delete, func, select, update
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
    REPORT_UPLOADED,
    REV_DRAFT,
    ExamReport,
)
from app.models.ops import JOB_QUEUED, JOB_RUNNING, STAGE_PENDING, Job, JobStage
from app.modules.intake.pipeline import AUTO_CUSTOMER_NOTE, parse_report_job

from .common import (
    _coerce_date,
    _find_job,
    _find_report_by_sha,
    _get_report,
    _latest_revision,
    _stage_list,
)
from .constants import RETRYABLE_ERROR_CODES
from .reads import get_report_detail

logger = logging.getLogger("zhixing.intake")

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

def delete_report(db: Session, report_id: str, *, org_id: str, actor_id: str) -> dict[str, Any]:
    """删除未生效报告（失败/未确认），清掉修订、job/stage 与原件文件。

    只允许删除「未生效」报告（failed/uploaded/extracted/reviewing）；已生效（effective）
    可能已经被方案/审计引用，误删不可逆；这类报告应该走退回/作废流程，而不是物理删除。
    """
    report = _get_report(db, report_id, org_id=org_id)
    if report.status == REPORT_EFFECTIVE:
        raise AppError(
            ErrorCode.INVALID_STATE,
            "已生效报告不能删除；请走作废/退回流程，避免破坏已签发方案与审计链",
            409,
        )
    jobs = list(
        db.scalars(
            select(Job).where(
                Job.related_type == "exam_report", Job.related_id == report.id
            )
        ).all()
    )
    if any(job.status in {JOB_QUEUED, JOB_RUNNING} for job in jobs):
        raise AppError(
            ErrorCode.INVALID_STATE,
            "解析任务正在排队或执行中，不能删除；请等待任务结束或先停止 worker",
            409,
        )

    file_keys = [key for key in (report.file_key, report.raw_text_key) if key]
    job_ids = [job.id for job in jobs]
    customer = db.get(Customer, report.customer_id)
    auto_customer = customer is not None and customer.note == AUTO_CUSTOMER_NOTE
    remaining_reports = 0
    if auto_customer and customer is not None:
        remaining_reports = int(
            db.scalar(
                select(func.count())
                .select_from(ExamReport)
                .where(
                    ExamReport.customer_id == customer.id,
                    ExamReport.id != report.id,
                )
            )
            or 0
        )

    log_audit(
        db,
        org_id=report.org_id,
        actor_id=actor_id,
        action="intake.delete",
        object_type="exam_report",
        object_id=report.id,
        before={
            "status": report.status,
            "error_code": report.error_code,
            "file_key": report.file_key,
        },
        after={"deleted": True},
    )

    if job_ids:
        db.execute(delete(JobStage).where(JobStage.job_id.in_(job_ids)))
        db.execute(delete(Job).where(Job.id.in_(job_ids)))
    db.delete(report)
    if auto_customer and remaining_reports == 0 and customer is not None:
        db.delete(customer)
    db.commit()

    storage = get_storage()
    for key in file_keys:
        try:
            storage.delete(key)
        except Exception:  # noqa: BLE001 - 文件清理失败不回滚已完成的业务删除
            logger.warning("删除报告文件失败 report=%s key=%s", report_id, key, exc_info=True)

    return {"deleted": True, "report_id": report_id}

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
