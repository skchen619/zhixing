"""本地账号登录 / 退出 / 当前身份。

session 模式只认 HttpOnly Cookie；demo 模式保留 X-User-Email，供离线测试与本地演示。
"""
from __future__ import annotations

import hmac
from types import SimpleNamespace

from fastapi import APIRouter, Depends, Request, Response
from fastapi.responses import RedirectResponse
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.deps import get_current_user, get_db
from app.core.auth import COOKIE_NAME, hash_password, issue_session_token, verify_password
from app.core.config import settings
from app.core.errors import AppError, ErrorCode
from app.core.oidc import (
    OIDC_TX_COOKIE,
    OidcInvalid,
    OidcUnavailable,
    authorization_url,
    decode_id_token,
    exchange_code,
    get_discovery,
    new_transaction,
    read_transaction,
    sign_transaction,
)
from app.core.rate_limit import enforce_rate_limit
from app.core.roles import ROLE_LABELS
from app.models.domain import Org, User

router = APIRouter()
# 未知邮箱也执行一次 scrypt，避免用响应时间枚举账号
_DUMMY_HASH = hash_password("not-a-real-password")
_STATE_MAX_AGE = 300


class LoginIn(BaseModel):
    email: str = Field(min_length=3, max_length=160)
    password: str = Field(min_length=1, max_length=200)


def _public_user(db: Session, user: User) -> dict:
    org = db.get(Org, user.org_id)
    if org is None:  # pragma: no cover
        raise AppError(ErrorCode.NOT_FOUND, "机构不存在", 404)
    return {
        "id": user.id,
        "email": user.email,
        "name": user.name,
        "role": user.role,
        "role_label": ROLE_LABELS.get(user.role, user.role),
        "org_id": org.id,
        "org_name": org.name,
        "auth_mode": settings.auth_mode,
    }


def _invalid_credentials() -> AppError:
    # 不区分邮箱不存在/密码错/停用，避免账号枚举
    return AppError(ErrorCode.UNAUTHORIZED, "邮箱或密码错误", 401)


def _oidc_error(reason: str) -> RedirectResponse:
    response = RedirectResponse(url=f"/login?error={reason}", status_code=302)
    response.delete_cookie(OIDC_TX_COOKIE, path="/")
    return response


@router.get("/auth/config", summary="认证模式（公开）")
def auth_config() -> dict:
    return {
        "auth_mode": settings.auth_mode,
        "provider_name": settings.oidc_provider_name,
        "login_url": "/api/v1/auth/oidc/login" if settings.auth_mode == "oidc" else None,
    }


@router.get("/auth/oidc/login", summary="跳转 OIDC IdP")
def oidc_login() -> RedirectResponse:
    if settings.auth_mode != "oidc":
        raise AppError(ErrorCode.INVALID_STATE, "当前未启用 OIDC", 400)
    try:
        discovery = get_discovery()
    except (OidcUnavailable, OidcInvalid):
        return _oidc_error("oidc_unavailable")
    tx = new_transaction()
    response = RedirectResponse(url=authorization_url(discovery, tx), status_code=302)
    response.set_cookie(
        key=OIDC_TX_COOKIE,
        value=sign_transaction(tx),
        max_age=_STATE_MAX_AGE,
        httponly=True,
        samesite="lax",
        secure=settings.app_env.strip().lower() in {"prod", "production"},
        path="/",
    )
    return response


@router.get("/auth/oidc/callback", summary="OIDC 回调")
def oidc_callback(request: Request, db: Session = Depends(get_db)) -> RedirectResponse:
    if settings.auth_mode != "oidc":
        return _oidc_error("oidc_disabled")

    tx = read_transaction(request.cookies.get(OIDC_TX_COOKIE))
    state = request.query_params.get("state", "")
    code = request.query_params.get("code", "")
    state_ok = bool(state) and tx is not None and hmac.compare_digest(
        tx.state.encode("utf-8"), state.encode("utf-8")
    )
    if not state_ok or not code:
        return _oidc_error("oidc_failed")

    try:
        discovery = get_discovery()
        id_token = exchange_code(code, tx.verifier, discovery)
        claims = decode_id_token(id_token, discovery, tx.nonce)
    except OidcUnavailable:
        return _oidc_error("oidc_unavailable")
    except OidcInvalid:
        return _oidc_error("oidc_failed")

    email = str(claims.get("email") or "").strip().lower()
    users = list(db.scalars(select(User).where(User.email == email)).all())
    if not email or len(users) != 1 or not users[0].is_active:
        return _oidc_error("oidc_user_not_found")
    user = users[0]

    response = RedirectResponse(url="/", status_code=302)
    response.set_cookie(
        key=COOKIE_NAME,
        value=issue_session_token(user.id, epoch=user.session_epoch),
        max_age=settings.session_max_age,
        httponly=True,
        samesite="lax",
        secure=settings.app_env.strip().lower() in {"prod", "production"},
        path="/",
    )
    response.delete_cookie(OIDC_TX_COOKIE, path="/")
    return response


@router.post("/auth/login", summary="本地账号登录")
def login(payload: LoginIn, request: Request, response: Response, db: Session = Depends(get_db)) -> dict:
    if settings.auth_mode != "session":
        hint = "当前是 OIDC 模式，请使用企业 SSO 登录" if settings.auth_mode == "oidc" else "当前是 demo 模式，请用演示身份切换"
        raise AppError(ErrorCode.INVALID_STATE, hint, 400)

    email = payload.email.strip().lower()
    client = request.client.host if request.client else "unknown"
    # 查库前按 IP+email 计数：未知邮箱同样限流，避免 429/401 差异枚举账号
    enforce_rate_limit(SimpleNamespace(id=f"login:{client}:{email}"), "login")

    users = list(db.scalars(select(User).where(User.email == email)).all())
    if len(users) != 1:
        verify_password(payload.password, _DUMMY_HASH)
        raise _invalid_credentials()
    user = users[0]
    if not user.is_active or not verify_password(payload.password, user.password_hash):
        raise _invalid_credentials()

    response.set_cookie(
        key=COOKIE_NAME,
        value=issue_session_token(user.id, epoch=user.session_epoch),
        max_age=settings.session_max_age,
        httponly=True,
        samesite="lax",
        secure=settings.app_env.strip().lower() in {"prod", "production"},
        path="/",
    )
    return _public_user(db, user)


@router.post("/auth/logout", summary="退出登录")
def logout(
    response: Response,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> dict:
    # 递增会话代际：同一用户的旧 token 全部失效（不依赖客户端删除 Cookie）
    user.session_epoch += 1
    db.commit()
    response.delete_cookie(COOKIE_NAME, path="/")
    return {"ok": True}


__all__ = ["router"]
