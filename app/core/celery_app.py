"""Celery 应用：Redis broker、无结果后端（job 表是唯一事实来源）。

worker 启动（Windows 必须 solo；本项目 .pylibs 无 console script，用 python -m）：
    python -m celery -A app.core.celery_app worker --loglevel=INFO --pool=solo
"""
from __future__ import annotations

from celery import Celery

from app.core.config import settings

celery_app = Celery(
    "zhixing",
    broker=settings.redis_url,
    include=["app.modules.intake.tasks"],
)

celery_app.conf.update(
    task_serializer="json",
    accept_content=["json"],
    result_serializer="json",
    # job 表就是状态源，不再写一份 Celery result
    task_ignore_result=True,
    # 长任务：worker 崩溃时消息回队；失败/超时正常 ack，避免无限重投
    task_acks_late=True,
    task_acks_on_failure_or_timeout=True,
    worker_prefetch_multiplier=1,
    broker_connection_retry_on_startup=True,
    # broker 故障时发布仍可能耗数秒（连接超时）；限制重试次数，避免无限等待
    task_publish_retry_policy={
        "max_retries": 0,
        "interval_start": 0,
        "interval_step": 0,
        "interval_max": 0,
    },
    broker_transport_options={"socket_connect_timeout": 2},
)


__all__ = ["celery_app"]
