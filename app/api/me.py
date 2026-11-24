"""当前身份：给 SPA 顶部展示与前端按钮显隐提供唯一事实来源。"""
from __future__ import annotations

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.api.deps import get_db, get_demo_user
from app.core.errors import AppError, ErrorCode
from app.core.roles import ROLE_LABELS
from app.models.domain import Org, User

router = APIRouter()


@router.get("/me", summary="当前身份与角色（演示身份，非登录态）")
def me(db: Session = Depends(get_db), user: User = Depends(get_demo_user)) -> dict:
    org = db.get(Org, user.org_id)
    if org is None:  # pragma: no cover - bootstrap/外键保证存在
        raise AppError(ErrorCode.NOT_FOUND, "机构不存在", 404)
    return {
        "id": user.id,
        "email": user.email,
        "name": user.name,
        "role": user.role,
        "role_label": ROLE_LABELS.get(user.role, user.role),
        "org_id": org.id,
        "org_name": org.name,
    }


__all__ = ["router"]
