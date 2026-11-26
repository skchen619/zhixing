"""API 路由汇总。各业务模块自带 router，这里只做挂载。"""
from fastapi import APIRouter

from app.api.auth import router as auth_router
from app.api.me import router as me_router
from app.modules.dashboard import router as dashboard_router
from app.modules.eval.router import router as eval_router
from app.modules.intake.router import router as intake_router
from app.modules.kb.router import router as kb_router
from app.modules.plan.router import router as plan_router
from app.modules.review.router import router as review_router

api_router = APIRouter(prefix="/api/v1")

api_router.include_router(auth_router, tags=["auth"])
api_router.include_router(me_router, tags=["me"])
api_router.include_router(intake_router, prefix="/intake", tags=["intake"])
api_router.include_router(kb_router, prefix="/kb", tags=["kb"])
api_router.include_router(plan_router, prefix="/plans", tags=["plan"])
api_router.include_router(eval_router, prefix="/eval", tags=["eval"])
api_router.include_router(dashboard_router, prefix="/dashboard", tags=["dashboard"])
api_router.include_router(review_router, prefix="/customers", tags=["review"])

__all__ = ["api_router"]
