"""Celery 异步解析（T1）：app 配置、投递、上传接线、失败 503。

测试不连真实 Redis：eager 用 memory://；投递失败用 monkeypatch。
"""
from __future__ import annotations

import datetime as dt
import hashlib
import sys
import uuid
from pathlib import Path

import pytest
from pydantic import ValidationError
from sqlalchemy import select

from app.core.celery_app import celery_app
from app.core.config import Settings, settings
from app.core.errors import ErrorCode
from app.core.jobs import get_or_create_job
from app.models.base import utcnow
from app.models.intake import ExamReport
from app.models.ops import JOB_QUEUED, JOB_RUNNING, AuditLog, Job
from app.modules.intake import tasks
from app.modules.intake.tasks import parse_report_task
from app.modules.intake import service as intake_service

sys.path.insert(0, str(Path(__file__).parent))
from test_api_spa_contract import _failed_report_with_job, _good_pdf  # noqa: E402
from test_intake import REPORT_TEXT, _render_pdf  # noqa: E402


def _pdf() -> bytes:
    return _render_pdf(REPORT_TEXT + f"\n备注：{uuid.uuid4().hex}")


def _upload(client, data: bytes | None = None):
    return client.post(
        "/api/v1/intake/reports",
        files={"file": ("report.pdf", data if data is not None else _pdf(), "application/pdf")},
    )


@pytest.fixture()
def eager_celery():
    conf = celery_app.conf
    old = (
        conf.task_always_eager,
        conf.task_eager_propagates,
        conf.broker_url,
    )
    conf.task_always_eager = True
    conf.task_eager_propagates = False
    conf.broker_url = "memory://"
    try:
        yield
    finally:
        conf.task_always_eager, conf.task_eager_propagates, conf.broker_url = old


def test_celery_app_config():
    assert celery_app.conf.broker_url == settings.redis_url
    assert celery_app.conf.task_ignore_result is True
    assert celery_app.conf.task_acks_late is True
    assert celery_app.conf.worker_prefetch_multiplier == 1


def test_task_mode_only_accepts_inline_or_celery():
    with pytest.raises(ValidationError):
        Settings(_env_file=None, task_mode="bogus")


def test_celery_upload_dispatches_without_parsing(client, db, monkeypatch):
    monkeypatch.setattr(settings, "task_mode", "celery")
    dispatched: list[str] = []
    monkeypatch.setattr(
        tasks.parse_report_task, "delay", lambda job_id: dispatched.append(job_id)
    )

    response = _upload(client)

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["status"] == "uploaded"
    assert body["job"]["status"] == "queued"
    assert dispatched == [body["job_id"]]
    db.expire_all()
    job = db.get(Job, body["job_id"])
    assert job is not None and job.status == "queued"


def test_celery_upload_eager_runs_pipeline(client, db, monkeypatch, eager_celery):
    monkeypatch.setattr(settings, "task_mode", "celery")

    response = _upload(client)

    assert response.status_code == 200, response.text
    body = response.json()
    db.expire_all()
    job = db.get(Job, body["job_id"])
    assert job is not None and job.status == "succeeded"
    assert body["job"]["status"] in {"running", "succeeded"}


def test_enqueue_failure_returns_503_and_keeps_queued(client, db, org_id, monkeypatch):
    monkeypatch.setattr(settings, "task_mode", "celery")
    data = _pdf()
    sha = hashlib.sha256(data).hexdigest()

    def _boom(_job_id: str) -> None:
        raise RuntimeError("redis down")

    monkeypatch.setattr(tasks.parse_report_task, "delay", _boom)

    response = _upload(client, data)

    assert response.status_code == 503, response.text
    body = response.json()["detail"]
    assert body["code"] == "JOB_QUEUE_UNAVAILABLE"
    # 报告与 job 已经落库，job 保持 queued，重传可再投递
    db.expire_all()
    report = db.scalar(
        select(ExamReport).where(ExamReport.org_id == org_id, ExamReport.file_sha256 == sha)
    )
    assert report is not None and report.status == "uploaded"
    job = db.scalar(select(Job).where(Job.related_id == report.id))
    assert job is not None and job.status == "queued"


def _queued_job(client, monkeypatch) -> str:
    """上传一份报告但不执行任务，返回 queued job id。"""
    monkeypatch.setattr(settings, "task_mode", "celery")
    monkeypatch.setattr(tasks.parse_report_task, "delay", lambda _job_id: None)
    response = _upload(client)
    assert response.status_code == 200, response.text
    return response.json()["job_id"]


def test_task_claims_queued_job_and_is_idempotent(client, db, monkeypatch):
    job_id = _queued_job(client, monkeypatch)
    db.expire_all()

    calls: list[str] = []
    original = tasks.parse_report_job
    monkeypatch.setattr(
        tasks,
        "parse_report_job",
        lambda session, job: (calls.append(job.id), original(session, job))[1],
    )

    parse_report_task(job_id)
    db.expire_all()
    job = db.get(Job, job_id)
    assert job.status == "succeeded"
    assert len(calls) == 1

    parse_report_task(job_id)  # 重复投递
    db.expire_all()
    assert len(calls) == 1, "重复投递不能再跑一次 pipeline"


def test_task_reclaims_stale_running_job(client, db, monkeypatch):
    job_id = _queued_job(client, monkeypatch)
    db.expire_all()
    job = db.get(Job, job_id)
    job.status = JOB_RUNNING
    job.started_at = utcnow() - dt.timedelta(seconds=settings.celery_stale_after_seconds + 5)
    db.commit()

    parse_report_task(job_id)

    db.expire_all()
    assert db.get(Job, job_id).status == "succeeded"


def test_task_does_not_claim_non_queued_job(db, org_id):
    job, _ = get_or_create_job(
        db, org_id=org_id, kind="report_parse",
        related_type="exam_report", related_id="rep_not_queued",
    )
    job.status = JOB_RUNNING
    job.started_at = utcnow()
    db.commit()

    parse_report_task(job.id)

    db.expire_all()
    assert db.get(Job, job.id).status == JOB_RUNNING


def test_task_marks_missing_report_failed_not_running(db, org_id):
    job, _ = get_or_create_job(
        db, org_id=org_id, kind="report_parse",
        related_type="exam_report", related_id="rep_missing_for_task",
    )
    db.commit()

    with pytest.raises(Exception):
        parse_report_task(job.id)

    db.expire_all()
    current = db.get(Job, job.id)
    assert current.status == "failed"
    assert current.error_code


def test_duplicate_upload_while_queued_redispatches(client, db, monkeypatch):
    monkeypatch.setattr(settings, "task_mode", "celery")
    calls: list[str] = []
    monkeypatch.setattr(tasks.parse_report_task, "delay", lambda job_id: calls.append(job_id))

    data = _pdf()
    first = _upload(client, data)
    second = _upload(client, data)

    assert second.status_code == 200
    assert second.json()["created"] is False
    assert len(calls) == 2, "queued 状态的幂等命中应允许再次投递"


def test_celery_reparse_dispatches_instead_of_422(client, db, org_id, monkeypatch, eager_celery):
    monkeypatch.setattr(settings, "task_mode", "celery")
    report = _failed_report_with_job(
        db, org_id, _good_pdf(), error_code=ErrorCode.EXTRACTION_FAILED
    )
    db.commit()

    response = client.post(f"/api/v1/intake/reports/{report.id}/reparse")

    assert response.status_code == 200, response.text
    db.expire_all()
    job = db.scalar(
        select(Job).where(Job.related_type == "exam_report", Job.related_id == report.id)
    )
    assert job is not None and job.status == "succeeded"
    assert db.get(ExamReport, report.id).status == "extracted"


def test_reparse_refuses_queued_or_running_job(client, db, org_id, monkeypatch):
    monkeypatch.setattr(settings, "task_mode", "celery")
    report = _failed_report_with_job(
        db, org_id, _good_pdf(), error_code=ErrorCode.EXTRACTION_FAILED
    )
    job = db.scalar(select(Job).where(Job.related_id == report.id))
    job.status = JOB_QUEUED
    db.commit()
    calls: list[str] = []
    monkeypatch.setattr(tasks.parse_report_task, "delay", lambda job_id: calls.append(job_id))

    response = client.post(f"/api/v1/intake/reports/{report.id}/reparse")

    assert response.status_code == 409, response.text
    assert calls == [], "正在排队/执行的 job 不能再投递一次"


def test_reparse_enqueue_failure_writes_no_success_audit(client, db, org_id, monkeypatch):
    monkeypatch.setattr(settings, "task_mode", "celery")
    report = _failed_report_with_job(
        db, org_id, _good_pdf(), error_code=ErrorCode.EXTRACTION_FAILED
    )
    db.commit()
    before = db.scalar(
        select(AuditLog).where(
            AuditLog.action == "intake.reparse", AuditLog.object_id == report.id
        )
    )

    def _boom(_job_id: str) -> None:
        raise RuntimeError("redis down")

    monkeypatch.setattr(tasks.parse_report_task, "delay", _boom)
    response = client.post(f"/api/v1/intake/reports/{report.id}/reparse")

    assert response.status_code == 503
    db.expire_all()
    after = db.scalar(
        select(AuditLog).where(
            AuditLog.action == "intake.reparse", AuditLog.object_id == report.id
        )
    )
    assert before is None and after is None
    job = db.scalar(select(Job).where(Job.related_id == report.id))
    assert job.status == "failed", "投递失败要恢复原状态，重解析按钮还能重试"

    # 恢复后允许再次重解析
    calls: list[str] = []
    monkeypatch.setattr(tasks.parse_report_task, "delay", lambda job_id: calls.append(job_id))
    retry = client.post(f"/api/v1/intake/reports/{report.id}/reparse")
    assert retry.status_code == 200, retry.text
    assert len(calls) == 1


def test_celery_retryable_failed_upload_redispatches(client, db, org_id, monkeypatch):
    monkeypatch.setattr(settings, "task_mode", "celery")
    data = _pdf()
    report = _failed_report_with_job(
        db, org_id, data, error_code=ErrorCode.EXTRACTION_FAILED
    )
    report.file_sha256 = hashlib.sha256(data).hexdigest()
    db.commit()
    calls: list[str] = []
    monkeypatch.setattr(tasks.parse_report_task, "delay", lambda job_id: calls.append(job_id))

    response = _upload(client, data)

    assert response.status_code == 200, response.text
    assert response.json()["created"] is False
    assert len(calls) == 1
    db.expire_all()
    job = db.scalar(select(Job).where(Job.related_id == report.id))
    assert job.status == JOB_QUEUED


def test_gate_rejects_active_parse_without_state_change(db, org_id):
    report = _failed_report_with_job(
        db, org_id, _pdf(), error_code=ErrorCode.EXTRACTION_FAILED
    )
    job = db.scalar(select(Job).where(Job.related_id == report.id))
    job.status = JOB_QUEUED
    db.commit()

    with pytest.raises(Exception) as exc:
        intake_service.confirm_basic(
            db, report.id, org_id=org_id, actor_id="usr_gate", patch=None
        )

    assert getattr(exc.value, "status_code", None) == 409
    db.expire_all()
    assert db.get(ExamReport, report.id).status == "failed", "门禁 409 不能改报告状态"
    assert db.get(Job, job.id).status == JOB_QUEUED


def test_celery_failed_upload_does_not_reset_running_job(client, db, org_id, monkeypatch):
    monkeypatch.setattr(settings, "task_mode", "celery")
    data = _pdf()
    report = _failed_report_with_job(
        db, org_id, data, error_code=ErrorCode.EXTRACTION_FAILED
    )
    report.file_sha256 = hashlib.sha256(data).hexdigest()
    job = db.scalar(select(Job).where(Job.related_id == report.id))
    job.status = JOB_RUNNING
    job.started_at = utcnow()
    db.commit()
    calls: list[str] = []
    monkeypatch.setattr(tasks.parse_report_task, "delay", lambda job_id: calls.append(job_id))

    response = _upload(client, data)

    assert response.status_code == 200, response.text
    assert calls == [], "worker 正在执行的 job 不能被上传入口重置/重投"
    db.expire_all()
    assert db.get(Job, job.id).status == JOB_RUNNING
