"""删除报告：只允许失败/未确认草稿；清理修订、job/stage、文件并写审计。"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest
from sqlalchemy import func, select

from app.core.errors import AppError
from app.core.storage import get_storage
from app.models.ops import AuditLog, Job, JobStage
from app.modules.intake import service

sys.path.insert(0, str(Path(__file__).parent))
from test_api_spa_contract import _failed_report_with_job, _good_pdf  # noqa: E402


def _failed(db, org_id):
    report = _failed_report_with_job(db, org_id, _good_pdf(), error_code="EXTRACTION_FAILED")
    db.commit()
    return report


def test_delete_failed_report_cleans_related_rows_and_file(db, org_id):
    report = _failed(db, org_id)
    file_key = report.file_key
    job = db.scalar(select(Job).where(Job.related_id == report.id))
    assert job is not None
    stage_count = db.scalar(
        select(func.count()).select_from(JobStage).where(JobStage.job_id == job.id)
    )
    assert stage_count > 0
    assert get_storage().exists(file_key)

    result = service.delete_report(db, report.id, org_id=org_id, actor_id="usr_delete")

    assert result["deleted"] is True
    db.expire_all()
    assert db.get(type(report), report.id) is None
    assert db.get(Job, job.id) is None
    assert db.scalar(
        select(func.count()).select_from(JobStage).where(JobStage.job_id == job.id)
    ) == 0
    assert not get_storage().exists(file_key)
    audit = db.scalar(
        select(AuditLog).where(
            AuditLog.action == "intake.delete", AuditLog.object_id == report.id
        )
    )
    assert audit is not None and audit.actor_id == "usr_delete"


def test_delete_effective_report_rejected(db, org_id):
    report = _failed(db, org_id)
    report.status = "effective"
    db.commit()

    with pytest.raises(AppError) as exc:
        service.delete_report(db, report.id, org_id=org_id, actor_id="usr_delete")

    assert exc.value.status_code == 409
    db.expire_all()
    assert db.get(type(report), report.id) is not None


def test_delete_report_with_active_job_rejected(db, org_id):
    report = _failed(db, org_id)
    job = db.scalar(select(Job).where(Job.related_id == report.id))
    job.status = "running"
    db.commit()

    with pytest.raises(AppError) as exc:
        service.delete_report(db, report.id, org_id=org_id, actor_id="usr_delete")

    assert exc.value.status_code == 409
    db.expire_all()
    assert db.get(Job, job.id) is not None


def test_reviewer_cannot_delete_but_consultant_can(client, db, org_id):
    report = _failed(db, org_id)

    denied = client.delete(
        f"/api/v1/intake/reports/{report.id}",
        headers={"X-User-Email": "reviewer@example.com"},
    )
    assert denied.status_code == 403

    allowed = client.delete(
        f"/api/v1/intake/reports/{report.id}",
        headers={"X-User-Email": "consultant@example.com"},
    )
    assert allowed.status_code == 200, allowed.text
    assert allowed.json()["deleted"] is True
