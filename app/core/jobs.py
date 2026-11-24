"""job / stage 的执行骨架：幂等键、阶段持久化、失败重跑时跳过已成功阶段。

设计要点（面试可以直接讲）：
1. idempotency_key 唯一索引兜住「重复提交」——同一份文件重复上传只会有一个 job；
2. 每个阶段自己建一行 job_stage，把 checkpoint 落库；重跑时 succeeded 的阶段直接跳过；
3. 错误只记 code，不把供应商原文写进库（不泄密、不污染日志）。
"""
from __future__ import annotations

import datetime as dt
from collections.abc import Callable
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.errors import ErrorCode
from app.models.base import utcnow
from app.models.ops import (
    JOB_FAILED,
    JOB_QUEUED,
    JOB_RUNNING,
    JOB_SUCCEEDED,
    STAGE_FAILED,
    STAGE_PENDING,
    STAGE_RUNNING,
    STAGE_SUCCEEDED,
    Job,
    JobStage,
)

StageHandler = Callable[[Job, JobStage], dict[str, Any] | None]


def get_or_create_job(
    db: Session,
    *,
    org_id: str,
    kind: str,
    idempotency_key: str | None = None,
    payload: dict[str, Any] | None = None,
    related_type: str | None = None,
    related_id: str | None = None,
) -> tuple[Job, bool]:
    """返回 (job, created)。已存在同幂等键的任务时直接复用，不新建。"""
    if idempotency_key:
        existing = db.scalar(select(Job).where(Job.idempotency_key == idempotency_key))
        if existing is not None:
            return existing, False
    job = Job(
        org_id=org_id,
        kind=kind,
        status=JOB_QUEUED,
        idempotency_key=idempotency_key,
        payload_json=payload,
        related_type=related_type,
        related_id=related_id,
    )
    db.add(job)
    db.flush()
    return job, True


def ensure_stages(db: Session, job: Job, names: list[str], checkpoints: dict[str, Any] | None = None) -> list[JobStage]:
    """按给定顺序创建（或复用）阶段行。已存在但失败的阶段会被重置为 pending 以便重跑。

    注意：阶段列表会演进（例如新增 ocr 阶段）。旧 job 里已存在阶段保留了当年的 seq，
    如果把新阶段插在中间而不重排，就会出现 `extract` 和 `ocr` 同为 seq=1 的冲突，
    `run_stages` 按 seq 排序时执行顺序变成随机——所以每次都对已有行重排 seq。
    """
    existing = {
        stage.name: stage
        for stage in db.scalars(select(JobStage).where(JobStage.job_id == job.id)).all()
    }
    stages: list[JobStage] = []
    for seq, name in enumerate(names):
        stage = existing.get(name)
        if stage is None:
            stage = JobStage(job_id=job.id, name=name, seq=seq, status=STAGE_PENDING)
            db.add(stage)
        else:
            stage.seq = seq  # 阶段列表可能变过，旧行必须重新编号
            if stage.status == STAGE_FAILED:
                stage.status = STAGE_PENDING
                stage.error_code = None
        if checkpoints and checkpoints.get(name) is not None:
            stage.checkpoint_json = checkpoints[name]
        stages.append(stage)
    db.flush()
    return stages


def run_stages(db: Session, job: Job, handlers: dict[str, StageHandler]) -> Job:
    """按 handlers 的插入顺序执行阶段；已成功且带 checkpoint 的阶段跳过。"""
    job.status = JOB_RUNNING
    job.started_at = job.started_at or utcnow()
    stages = {name: stage for name, stage in
              ((s.name, s) for s in db.scalars(select(JobStage).where(JobStage.job_id == job.id)).all())}
    ordered = sorted(stages.values(), key=lambda s: s.seq)
    for stage in ordered:
        handler = handlers.get(stage.name)
        if handler is None:
            continue
        if stage.status == STAGE_SUCCEEDED:
            continue  # 断点续跑
        stage.status = STAGE_RUNNING
        stage.started_at = utcnow()
        stage.attempts += 1
        job.attempts = max(job.attempts, stage.attempts)
        db.commit()
        try:
            checkpoint = handler(job, stage) or {}
        except Exception as exc:  # noqa: BLE001 - 阶段失败要落库并保留错误码
            # 先回滚：handler 可能已经 flush 了半成品（例如指南已建但分片没写），
            # 直接 commit 会把这些半成品固化进库，后续按幂等键短路返回「0 分片指南」。
            db.rollback()
            stage = db.get(JobStage, stage.id)
            job = db.get(Job, job.id)
            stage.status = STAGE_FAILED
            stage.error_code = getattr(exc, "code", ErrorCode.JOB_FAILED)
            stage.finished_at = utcnow()
            job.status = JOB_FAILED
            job.error_code = stage.error_code
            job.finished_at = utcnow()
            job.message = str(exc)[:500]
            try:
                db.commit()
            except Exception:  # noqa: BLE001 - 状态落库本身失败时不能掩盖原始异常
                db.rollback()
            raise
        stage.status = STAGE_SUCCEEDED
        stage.checkpoint_json = {**(stage.checkpoint_json or {}), **checkpoint}
        stage.finished_at = utcnow()
        db.commit()

    job.status = JOB_SUCCEEDED
    job.finished_at = utcnow()
    job.error_code = None
    db.commit()
    return job


def utcnow_or_none() -> dt.datetime | None:  # pragma: no cover - 便捷函数
    return utcnow()
