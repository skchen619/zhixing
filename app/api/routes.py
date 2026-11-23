"""API 路由汇总。各业务模块自带 router，这里只做挂载。"""
from fastapi import APIRouter

from app.modules.dashboard import router as dashboard_router
from app.modules.eval.router import router as eval_router
from app.modules.intake.router import router as intake_router
from app.modules.kb.router import router as kb_router
from app.modules.plan.router import router as plan_router

api_router = APIRouter(prefix="/api/v1")

api_router.include_router(intake_router, prefix="/intake", tags=["intake"])
api_router.include_router(kb_router, prefix="/kb", tags=["kb"])
api_router.include_router(plan_router, prefix="/plans", tags=["plan"])
api_router.include_router(eval_router, prefix="/eval", tags=["eval"])
api_router.include_router(dashboard_router, prefix="/dashboard", tags=["dashboard"])

__all__ = ["api_router"]
