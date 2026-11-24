"""FastAPI 入口。

启动顺序：建表（SQLite 开发模式）→ 演示机构/用户 → 挂载 /api/v1 路由。
`uvicorn app.main:app --reload` 即可跑起来，打开 /docs 看接口。
"""
from __future__ import annotations

import logging
import secrets
from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from starlette.middleware.trustedhost import TrustedHostMiddleware
from sqlalchemy import text

from app.api.routes import api_router
from app.core import bootstrap
from app.core.config import PROJECT_ROOT, settings
from app.core.db import engine
from app.core.errors import AppError, ErrorCode
from app.core.storage import get_storage
from app.llm.registry import get_llm
from app.web.views import STATIC_DIR
from app.web.views import router as web_router

logging.basicConfig(level=settings.log_level, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
logger = logging.getLogger("zhixing")

# 前端构建产物（Vue 3 SPA）。不入库；演示/测试前需要 `npm run build`。
WEB_DIST = PROJECT_ROOT / "web" / "dist"
# 这些前缀由后端自己处理，SPA 兜底路由不能把它们吞成 index.html
_RESERVED_PREFIXES = ("api/", "health", "docs", "redoc", "openapi.json", "legacy", "static", "assets")

# /health/deps 与 /health/workers 的本机放行名单；testclient/testserver 仅测试客户端用
_LOCAL_HEALTH_HOSTS = {"127.0.0.1", "::1", "localhost", "testclient", "testserver"}


def _health_access_allowed(request: Request) -> bool:
    """运维面鉴权：配了 token 就必须带；没配 token 只允许本机/测试客户端。"""
    if settings.health_token:
        supplied = request.headers.get("X-Health-Token", "")
        return secrets.compare_digest(
            supplied.encode("utf-8"), settings.health_token.encode("utf-8")
        )
    client = request.client
    host = client.host if client is not None else ""
    return host in _LOCAL_HEALTH_HOSTS


@asynccontextmanager
async def lifespan(_app: FastAPI):
    bootstrap.bootstrap_all()
    logger.info("启动完成：provider=%s task_mode=%s db=%s",
                settings.llm_provider, settings.task_mode,
                "postgresql" if settings.is_postgres else "sqlite")
    yield


def create_app() -> FastAPI:
    docs_enabled = (
        settings.enable_api_docs
        and settings.app_env.strip().lower() not in {"prod", "production"}
    )
    app = FastAPI(
        title="知衡 · 检后健康干预平台",
        description=(
            "体检报告 → 指标结构化 → 人工核对 → 可溯源干预方案 → 28 天计划 → 评测闭环。\n\n"
            "演示身份：所有接口默认使用 .env 里的演示账号，可用 `X-User-Email` 头切换。"
        ),
        version="0.1.0",
        lifespan=lifespan,
        docs_url="/docs" if docs_enabled else None,
        redoc_url="/redoc" if docs_enabled else None,
        openapi_url="/openapi.json" if docs_enabled else None,
    )
    logger.info("API docs=%s（app_env=%s）", "on" if docs_enabled else "off", settings.app_env)
    # Host 白名单：没有它，任意恶意网页都能用 DNS rebinding 打到 127.0.0.1 的本地服务，
    # 读报告 PII、触发上传甚至触发付费 OCR 调用。默认只允许本机 + 测试客户端。
    allowed_hosts = [host.strip() for host in settings.trusted_hosts.split(",") if host.strip()]
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=allowed_hosts or ["127.0.0.1", "localhost"])
    @app.middleware("http")
    async def security_headers(request, call_next):
        """基础安全响应头：防 MIME 嗅探、点击劫持、Referer 泄漏；SPA 加最小 CSP。

        CSP 只允许同源脚本/样式（构建产物都是外部文件，模板里没有内联 script）；
        style 'unsafe-inline' 是给 Element Plus 的内联 style 属性与旧版页面用的。
        """
        response = await call_next(request)
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "DENY")
        response.headers.setdefault("Referrer-Policy", "no-referrer")
        # API 响应（含 404/错误 JSON）一律不缓存：原件/报告接口都带 PII，错误响应也不能进浏览器缓存
        if request.url.path.startswith("/api/"):
            response.headers.setdefault("Cache-Control", "no-store")
        response.headers.setdefault(
            "Content-Security-Policy",
            "default-src 'self'; img-src 'self' data:; style-src 'self' 'unsafe-inline'; "
            "script-src 'self'; worker-src 'self' blob:; connect-src 'self'; frame-ancestors 'none'",
        )
        return response

    app.include_router(api_router)
    # 旧版 Jinja2 页面挪到 /legacy/*：换 SPA 期间保留一个版本做回滚兜底，验收后再决定是否删除
    app.include_router(web_router, prefix="/legacy")
    # 前端：静态资源 + 服务端渲染页面（/static 与 6 个页面路由，见 app/web/views.py）
    app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")
    # Vue 3 SPA 的构建产物（assets 由 vite 生成）。check_dir=False：构建产物可能晚于进程启动才生成，
    # 不在这里抛错，重新 build 后无需重启服务；文件不存在时自然 404。
    app.mount("/assets", StaticFiles(directory=str(WEB_DIST / "assets"), check_dir=False), name="web-assets")

    @app.get("/health", tags=["ops"], summary="存活检查")
    def health() -> dict:
        return {"service": "zhixing-api", "status": "ok", "env": settings.app_env}

    @app.get("/health/deps", tags=["ops"], summary="依赖聚合检查")
    def health_deps(request: Request) -> dict:
        if not _health_access_allowed(request):
            raise AppError(ErrorCode.PERMISSION_DENIED, "健康检查需要 X-Health-Token 或本机访问", 403)
        checks: dict[str, str] = {}
        try:
            with engine.connect() as conn:
                conn.execute(text("SELECT 1"))
            checks["database"] = "ok"
        except Exception as exc:  # noqa: BLE001
            checks["database"] = f"error: {type(exc).__name__}"
        try:
            checks["storage"] = get_storage().health()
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
    def health_workers(request: Request) -> dict:
        if not _health_access_allowed(request):
            raise AppError(ErrorCode.PERMISSION_DENIED, "健康检查需要 X-Health-Token 或本机访问", 403)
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

    # 必须最后注册：catch-all 会把「注册在它之后的路由」全部吞掉（/health 就曾因此变成 503）
    # 必须最后注册：catch-all 会把「注册在它之后的路由」全部吞掉（/health 就曾因此变成 503）
    @app.get("/legacy", include_in_schema=False)
    def legacy_root_redirect():
        # /legacy（无尾斜杠）不该 404：浏览器手输地址时定向到正式路径
        return RedirectResponse("/legacy/", status_code=307)

    @app.get("/{path:path}", include_in_schema=False)
    def spa_fallback(path: str):
        if path.startswith(_RESERVED_PREFIXES):
            # 保留前缀下的未知路径就该 404，不能拿 index.html 假装 200（否则 /api/typo 会变成前端页面）
            raise HTTPException(status_code=404)
        index_html = WEB_DIST / "index.html"
        if not index_html.exists():
            # 没构建前端时，旧版页面（/legacy/*）里的绝对链接 /reports 不应掉进 503 死胡同：
            # 前 4 个页面在旧版里都有对应页，直接 302 到 /legacy/ 同名路径，回滚兜底才真的可用。
            head = path.split("/", 1)[0]
            if head in ("reports", "plans", "search", "guidelines"):
                return RedirectResponse(f"/legacy/{path}", status_code=307)
            raise HTTPException(
                status_code=503,
                detail="前端未构建：请先在 web/ 目录执行 `npm install && npm run build`（或临时访问 /legacy/ 使用旧版页面）",
            )
        return FileResponse(index_html)

    return app


app = create_app()

__all__ = ["app", "create_app", "AppError"]
