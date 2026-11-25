"""任务投递封装：只在这里延迟 import Celery，inline/未安装环境不受影响。"""
from __future__ import annotations

from app.core.errors import AppError, ErrorCode


def enqueue_report_parse(job_id: str) -> None:
    """投递报告解析任务；broker 不可用时转成 503，报告/job 已落库保持 queued。"""
    try:
        from app.modules.intake.tasks import parse_report_task

        parse_report_task.delay(job_id)
    except Exception as exc:  # noqa: BLE001 - 连接/序列化/未安装统一转可操作错误
        raise AppError(
            ErrorCode.JOB_QUEUE_UNAVAILABLE,
            "任务队列暂不可用，请稍后重试；报告已保存，重传同一文件可再次投递",
            503,
        ) from exc
