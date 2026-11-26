"""intake 接口层（契约见 docs/CONTRACTS.md 第 4 节）。

接口只负责参数解析与身份注入；三级门禁的状态校验全部放在 service 里，
这样 CLI、Celery 任务、HTTP 接口三条入口的行为完全一致，
不会出现「接口能过、脚本能绕过」的分叉——医疗流程里这种分叉等于合规漏洞。
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, File, Form, Query, Response, UploadFile
from sqlalchemy.orm import Session

from app.api.deps import get_db, get_demo_user, require_role
from app.core.config import settings
from app.core.errors import AppError, ErrorCode
from app.core.rate_limit import enforce_rate_limit
from app.core.roles import ROLE_ADMIN, ROLE_CONSULTANT
from app.models.domain import User
from app.modules.intake import service
from app.modules.intake.schemas import (
    BasicConfirmRequest,
    MetricReviewRequest,
    ReportCreateResponse,
    ReportDetail,
)

router = APIRouter()


@router.post("/reports", response_model=ReportCreateResponse, summary="上传体检报告并触发解析")
def create_report(
    file: UploadFile = File(..., description="体检报告 PDF（也接受文本型 PDF）"),
    customer_id: str | None = Form(default=None, description="复用已有客户；不传则按抽取结果自动建档"),
    report_date: str | None = Form(default=None, description="体检日期（不传则由抽取结果推断）"),
    source_system: str = Form(default="upload"),
    db: Session = Depends(get_db),
    user: User = Depends(require_role(ROLE_CONSULTANT, ROLE_ADMIN)),
) -> dict[str, Any]:
    # 边读边限流：不设限时一个超大 upload 就能把进程内存打满（DoS）。
    # 注意 Content-Length 不可信，必须按实际读到的字节数计（见 _read_limited）。
    data = _read_limited(file.file, settings.max_upload_mb * 1024 * 1024)
    report, job, created = service.create_report(
        db,
        org_id=user.org_id,
        customer_id=customer_id,
        filename=file.filename or "report.pdf",
        data=data,
        report_date=report_date,
        source_system=source_system,
    )
    # 重新读一次详情，让前端在同一个响应里拿到 job/stage 进度（inline 模式下已经跑完）
    detail = service.get_report_detail(db, report.id, org_id=user.org_id)
    return {
        "report_id": report.id,
        "customer_id": report.customer_id,
        "job_id": job.id if job is not None else None,
        "status": report.status,
        "created": created,
        "job": detail["job"],
    }


@router.get("/reports/{report_id}", response_model=ReportDetail, summary="报告详情（修订/指标/job 进度）")
def get_report(
    report_id: str,
    db: Session = Depends(get_db),
    user: User = Depends(get_demo_user),
) -> dict[str, Any]:
    return service.get_report_detail(db, report_id, org_id=user.org_id)


@router.post("/reports/{report_id}/confirm-basic", response_model=ReportDetail,
             summary="门禁1：确认基础信息")
def confirm_basic(
    report_id: str,
    body: BasicConfirmRequest,
    db: Session = Depends(get_db),
    user: User = Depends(require_role(ROLE_CONSULTANT, ROLE_ADMIN)),
) -> dict[str, Any]:
    patch = {
        key: value
        for key, value in body.model_dump(exclude_none=True).items()
        if key in service.ALLOWED_BASIC_PATCH
    }
    service.confirm_basic(db, report_id, org_id=user.org_id, actor_id=user.id, patch=patch)
    return service.get_report_detail(db, report_id, org_id=user.org_id)


@router.put("/reports/{report_id}/metrics", response_model=ReportDetail,
            summary="门禁2：批量采纳/纠偏指标")
def review_metrics(
    report_id: str,
    body: MetricReviewRequest,
    db: Session = Depends(get_db),
    user: User = Depends(require_role(ROLE_CONSULTANT, ROLE_ADMIN)),
) -> dict[str, Any]:
    service.review_metrics(db, report_id, org_id=user.org_id, actor_id=user.id,
                           items=[item.model_dump() for item in body.items])
    return service.get_report_detail(db, report_id, org_id=user.org_id)


@router.post("/reports/{report_id}/confirm-effective", response_model=ReportDetail,
             summary="门禁3：确认生效（切换 effective 指针并冻结快照）")
def confirm_effective(
    report_id: str,
    db: Session = Depends(get_db),
    user: User = Depends(require_role(ROLE_CONSULTANT, ROLE_ADMIN)),
) -> dict[str, Any]:
    service.confirm_effective(db, report_id, org_id=user.org_id, actor_id=user.id)
    return service.get_report_detail(db, report_id, org_id=user.org_id)


@router.get("/reports", summary="报告列表（SPA 表格用，按创建时间倒序）")
def list_reports(
    status: str | None = Query(default=None, description="按报告状态筛选，如 effective/failed"),
    limit: int = Query(default=200, ge=1, le=500),
    db: Session = Depends(get_db),
    user: User = Depends(get_demo_user),
) -> dict[str, Any]:
    items = service.list_reports(db, org_id=user.org_id, status=status, limit=limit)
    return {"items": items, "total": len(items)}


@router.get("/reports/{report_id}/original", summary="查看原件 PDF（inline 预览，写审计；默认不可下载）")
def get_original(
    report_id: str,
    db: Session = Depends(get_db),
    user: User = Depends(get_demo_user),
) -> Response:
    enforce_rate_limit(user, "original")
    data, filename = service.open_original(db, report_id, org_id=user.org_id, actor_id=user.id)
    disposition = "attachment" if settings.allow_original_download else "inline"
    return Response(
        content=data,
        media_type="application/pdf",
        headers={
            "Content-Disposition": f'{disposition}; filename="{filename}"',
            "Cache-Control": "no-store",
            "X-Content-Type-Options": "nosniff",
        },
    )


@router.delete("/reports/{report_id}", summary="删除报告（仅失败/未确认草稿）")
def delete_report(
    report_id: str,
    db: Session = Depends(get_db),
    user: User = Depends(require_role(ROLE_CONSULTANT, ROLE_ADMIN)),
) -> dict:
    return service.delete_report(db, report_id, org_id=user.org_id, actor_id=user.id)


@router.post("/reports/{report_id}/reparse", summary="重新解析失败报告（受次数上限约束）")
def reparse_report(
    report_id: str,
    db: Session = Depends(get_db),
    user: User = Depends(require_role(ROLE_CONSULTANT, ROLE_ADMIN)),
) -> dict[str, Any]:
    return service.reparse_report(db, report_id, org_id=user.org_id, actor_id=user.id)


@router.get("/metrics/summary", summary="看板：异常分布/采纳率/低置信度待审")
def metrics_summary(
    db: Session = Depends(get_db),
    user: User = Depends(get_demo_user),
) -> dict[str, Any]:
    return service.metrics_summary(db, user.org_id)


__all__ = ["router"]


def _read_limited(stream, limit_bytes: int, chunk_size: int = 1024 * 1024) -> bytes:
    """边读边算体积：超过上限立刻 413，避免先把几个 GB 读进内存再判大小（DoS 面）。

    Content-Length 不可信（chunked/伪造），所以必须按实际读到字节数计。
    """
    chunks: list[bytes] = []
    total = 0
    while True:
        chunk = stream.read(chunk_size)
        if not chunk:
            break
        total += len(chunk)
        if total > limit_bytes:
            raise AppError(
                ErrorCode.VALIDATION_FAILED,
                f"文件超过 {settings.max_upload_mb}MB 上限，请压缩或拆分后上传",
                413,
            )
        chunks.append(chunk)
    return b"".join(chunks)