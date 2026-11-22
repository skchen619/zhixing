"""FastAPI 入口。

启动顺序：建表（SQLite 开发模式）→ 演示机构/用户 → 挂载 /api/v1 路由。
`uvicorn app.main:app --reload` 即可跑起来，打开 /docs 看接口。
"""
from __future__ import annotations

import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles
from starlette.middleware.trustedhost import TrustedHostMiddleware
from sqlalchemy import text

from app.api.routes import api_router
from app.core import bootstrap
from app.core.config import settings
from app.core.db import engine
from app.core.errors import AppError
from app.core.storage import get_storage
from app.llm.registry import get_llm
from app.web.views import STATIC_DIR
from app.web.views import router as web_router

logging.basicConfig(level=settings.log_level, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
logger = logging.getLogger("zhixing")


@asynccontextmanager
async def lifespan(_app: FastAPI):
    bootstrap.bootstrap_all()
    logger.info("启动完成：provider=%s task_mode=%s db=%s",
                settings.llm_provider, settings.task_mode,
                "postgresql" if settings.is_postgres else "sqlite")
    yield


def create_app() -> FastAPI:
    app = FastAPI(
        title="知衡 · 检后健康干预平台",
        description=(
            "体检报告 → 指标结构化 → 人工核对 → 可溯源干预方案 → 28 天计划 → 评测闭环。\n\n"
            "演示身份：所有接口默认使用 .env 里的演示账号，可用 `X-User-Email` 头切换。"
        ),
        version="0.1.0",
        lifespan=lifespan,
    )
    # Host 白名单：没有它，任意恶意网页都能用 DNS rebinding 打到 127.0.0.1 的本地服务，
    # 读报告 PII、触发上传甚至触发付费 OCR 调用。默认只允许本机 + 测试客户端。
    allowed_hosts = [host.strip() for host in settings.trusted_hosts.split(",") if host.strip()]
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=allowed_hosts or ["127.0.0.1", "localhost"])
    app.include_router(api_router)
    # 前端：静态资源 + 服务端渲染页面（/static 与 6 个页面路由，见 app/web/views.py）
    app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")
    app.include_router(web_router)

    @app.get("/health", tags=["ops"], summary="存活检查")
    def health() -> dict:
        return {"service": "zhixing-api", "status": "ok", "env": settings.app_env}

    @app.get("/health/deps", tags=["ops"], summary="依赖聚合检查")
    def health_deps() -> dict:
        checks: dict[str, str] = {}
        try:
            with engine.connect() as conn:
                conn.execute(text("SELECT 1"))
            checks["database"] = "ok"
        except Exception as exc:  # noqa: BLE001
            checks["database"] = f"error: {type(exc).__name__}"
        try:
            storage = get_storage()
            checks["storage"] = "ok" if storage.root.exists() else "missing"
        except Exception as exc:  # noqa: BLE001
            checks["storage"] = f"error: {type(exc).__name__}"
        try:
            llm = get_llm()
            checks["llm"] = f"ok ({llm.provider})"
        except Exception as exc:  # noqa: BLE001
            checks["llm"] = f"error: {type(exc).__name__}"
        checks["task_mode"] = settings.task_mode
        healthy = all(v.startswith("ok") for k, v in checks.items() if k != "task_mode")
        return {"status": "ok" if healthy else "degraded", "checks": checks}

    @app.get("/health/workers", tags=["ops"], summary="任务执行与模型调用概览")
    def health_workers() -> dict:
        from sqlalchemy import func, select

        from app.core.db import SessionLocal
        from app.models.ops import AiTrace, Job

        with SessionLocal() as db:
            job_counts = dict(
                db.execute(select(Job.status, func.count()).group_by(Job.status)).all()
            )
            traces = db.execute(
                select(func.count(), func.coalesce(func.sum(AiTrace.cost_cny), 0.0),
                       func.coalesce(func.avg(AiTrace.latency_ms), 0.0))
            ).one()
        return {
            "jobs": job_counts,
            "traces": {"count": traces[0], "cost_cny": round(traces[1], 4),
                       "avg_latency_ms": round(traces[2], 1)},
        }

    return app


app = create_app()

__all__ = ["app", "create_app", "AppError"]
