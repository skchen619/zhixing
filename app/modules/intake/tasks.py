"""报告解析 Celery 任务：按 job id 认领后调用现有 pipeline。"""
from __future__ import annotations

import datetime as dt

from sqlalchemy import and_, or_, select, update

from app.core.celery_app import celery_app
from app.core.config import settings
from app.core.db import SessionLocal
from app.core.errors import ErrorCode
from app.models.base import utcnow
from app.models.ops import (
    JOB_FAILED,
    JOB_QUEUED,
    JOB_RUNNING,
    JOB_SUCCEEDED,
    STAGE_FAILED,
    STAGE_RUNNING,
    Job,
    JobStage,
)
from app.modules.intake.pipeline import parse_report_job


def _mark_failed_if_still_running(db, job_id: str, exc: Exception) -> None:
    """pipeline 在 run_stages 之前就抛异常（如报告不存在）时的兜底，避免 job 卡 running。"""
    job = db.get(Job, job_id)
    if job is None or job.status in {JOB_FAILED, JOB_SUCCEEDED}:
        return
    job.status = JOB_FAILED
    job.error_code = getattr(exc, "code", ErrorCode.JOB_FAILED)
    job.message = str(exc)[:500]
    job.finished_at = utcnow()
    running_stages = db.scalars(
        select(JobStage).where(JobStage.job_id == job_id, JobStage.status == STAGE_RUNNING)
    ).all()
    for stage in running_stages:
        stage.status = STAGE_FAILED
        stage.error_code = job.error_code
        stage.finished_at = utcnow()
    db.commit()


@celery_app.task(name="intake.parse_report", ignore_result=True, acks_late=True)
def parse_report_task(job_id: str) -> None:
    """worker 入口：条件认领 queued（或失联超时的 running）job，重复投递直接返回。"""
    with SessionLocal() as db:
        stale_before = utcnow() - dt.timedelta(seconds=settings.celery_stale_after_seconds)
        claimed = db.execute(
            update(Job)
            .where(
                Job.id == job_id,
                or_(
                    Job.status == JOB_QUEUED,
                    and_(
                        Job.status == JOB_RUNNING,
                        or_(Job.started_at.is_(None), Job.started_at < stale_before),
                    ),
                ),
            )
            .values(
                status=JOB_RUNNING,
                started_at=utcnow(),
                error_code=None,
                finished_at=None,
                message=None,
            )
        ).rowcount
        db.commit()
        if not claimed:
            return  # 已执行/正在执行/已被别的消息认领

        job = db.get(Job, job_id)
        try:
            parse_report_job(db, job)
        except Exception as exc:
            db.rollback()
            _mark_failed_if_still_running(db, job_id, exc)
            raise


__all__ = ["parse_report_task"]
