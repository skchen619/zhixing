"""本地账号密码与会话令牌。

不引入第三方密码库：`hashlib.scrypt` 是标准库、参数可调、足够慢；会话用 HMAC 签名，
服务端不存 session 表（个人项目取舍，吊销靠轮换 SESSION_SECRET）。
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import secrets
import time
from dataclasses import dataclass

from app.core.config import settings

COOKIE_NAME = "zhixing_session"
_SCRYPT_N = 2**15
_SCRYPT_R = 8
_SCRYPT_P = 1
_SCRYPT_DKLEN = 32
# OpenSSL 默认 maxmem 约 32MB，N=2^15/r=8 需要 32MB+ 余量；显式放宽
_SCRYPT_MAXMEM = 64 * 1024 * 1024


@dataclass(frozen=True)
class SessionClaims:
    uid: str
    epoch: int



def _b64e(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def _b64d(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def hash_password(password: str) -> str:
    """返回 `scrypt$n$r$p$salt$hash`；salt/哈希都 base64url。"""
    if not password:
        raise ValueError("密码不能为空")
    salt = secrets.token_bytes(16)
    digest = hashlib.scrypt(
        password.encode("utf-8"), salt=salt,
        n=_SCRYPT_N, r=_SCRYPT_R, p=_SCRYPT_P, dklen=_SCRYPT_DKLEN,
        maxmem=_SCRYPT_MAXMEM,
    )
    return f"scrypt${_SCRYPT_N}${_SCRYPT_R}${_SCRYPT_P}${_b64e(salt)}${_b64e(digest)}"


def verify_password(password: str, encoded: str | None) -> bool:
    if not password or not encoded:
        return False
    try:
        scheme, n, r, p, salt_b64, digest_b64 = encoded.split("$", 5)
        if scheme != "scrypt":
            return False
        salt = _b64d(salt_b64)
        expected = _b64d(digest_b64)
        actual = hashlib.scrypt(
            password.encode("utf-8"), salt=salt,
            n=int(n), r=int(r), p=int(p), dklen=len(expected), maxmem=_SCRYPT_MAXMEM,
        )
    except (TypeError, ValueError):
        return False
    return hmac.compare_digest(actual, expected)


def issue_session_token(user_id: str, *, epoch: int = 0, now: float | None = None) -> str:
    issued = int(now if now is not None else time.time())
    payload = json.dumps(
        {"uid": user_id, "ep": int(epoch), "iat": issued}, separators=(",", ":")
    ).encode("utf-8")
    body = _b64e(payload)
    sig = hmac.new(settings.session_secret.encode("utf-8"), body.encode("ascii"), hashlib.sha256).digest()
    return f"{body}.{_b64e(sig)}"


def read_session_token(token: str | None, *, now: float | None = None) -> SessionClaims | None:
    """校验签名与有效期；失败返回 None，不区分“过期/篡改”避免给攻击者反馈。"""
    if not token or "." not in token:
        return None
    body, sig_b64 = token.rsplit(".", 1)
    try:
        # body 来自 Cookie，可能是非 ASCII；提前在 try 内处理，避免 500
        expected = hmac.new(
            settings.session_secret.encode("utf-8"), body.encode("ascii"), hashlib.sha256
        ).digest()
        given = _b64d(sig_b64)
    except (UnicodeError, ValueError):
        return None
    if not hmac.compare_digest(given, expected):
        return None
    try:
        payload = json.loads(_b64d(body))
        uid = payload["uid"]
        issued = int(payload["iat"])
        epoch = int(payload.get("ep", 0))
    except (KeyError, TypeError, ValueError):
        return None
    current = now if now is not None else time.time()
    if current - issued > settings.session_max_age or issued > current + 60:
        return None
    return SessionClaims(uid=str(uid), epoch=epoch) if uid else None


__all__ = [
    "COOKIE_NAME",
    "SessionClaims",
    "hash_password",
    "verify_password",
    "issue_session_token",
    "read_session_token",
]
