"""通用 OIDC 客户端：Discovery、Authorization Code + PKCE、JWKS 验签。

只依赖 httpx + PyJWT(crypto)。真实 IdP 由部署者配置；测试用 fake discovery/JWKS。
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import secrets
import time
from dataclasses import dataclass
from urllib.parse import urlencode

import httpx

from app.core.config import settings

OIDC_TX_COOKIE = "zhixing_oidc_tx"
_TX_MAX_AGE = 300
_DISCOVERY_TTL = 3600
_JWKS_TTL = 300
_discovery_cache: tuple[float, str, "Discovery"] | None = None
_jwks_cache: dict[str, tuple[float, dict]] = {}


class OidcUnavailable(Exception):
    """IdP/发现/JWKS 不可用 → 503 或登录页错误。"""


class OidcInvalid(Exception):
    """state/nonce/ID Token 校验失败。"""


@dataclass(frozen=True)
class Discovery:
    issuer: str
    authorization_endpoint: str
    token_endpoint: str
    jwks_uri: str


@dataclass(frozen=True)
class Transaction:
    state: str
    nonce: str
    verifier: str


def reset_oidc_cache() -> None:
    global _discovery_cache
    _discovery_cache = None
    _jwks_cache.clear()


def _b64e(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def _b64d(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def get_discovery(*, now: float | None = None) -> Discovery:
    global _discovery_cache
    issuer = settings.oidc_issuer.strip().rstrip("/")
    if not issuer:
        raise OidcUnavailable("OIDC_ISSUER 未配置")
    current = now if now is not None else time.time()
    if _discovery_cache is not None:
        expires, cached_issuer, cached = _discovery_cache
        if cached_issuer == issuer and expires > current:
            return cached

    url = f"{issuer}/.well-known/openid-configuration"
    try:
        response = httpx.get(url, timeout=10.0, follow_redirects=True)
        response.raise_for_status()
        doc = response.json()
    except (httpx.HTTPError, ValueError) as exc:
        raise OidcUnavailable("OIDC discovery 不可用") from exc

    if str(doc.get("issuer", "")).rstrip("/") != issuer:
        raise OidcInvalid("discovery issuer 与配置不一致")
    try:
        discovery = Discovery(
            # 使用 IdP 文档里的原始 issuer（可能带尾斜杠），PyJWT 的 iss 是精确比较
            issuer=str(doc["issuer"]),
            authorization_endpoint=str(doc["authorization_endpoint"]),
            token_endpoint=str(doc["token_endpoint"]),
            jwks_uri=str(doc["jwks_uri"]),
        )
    except KeyError as exc:
        raise OidcInvalid(f"discovery 缺字段: {exc.args[0]}") from exc
    _discovery_cache = (current + _DISCOVERY_TTL, issuer, discovery)
    return discovery


def new_transaction() -> Transaction:
    verifier = secrets.token_urlsafe(48)
    return Transaction(
        state=secrets.token_urlsafe(32),
        nonce=secrets.token_urlsafe(32),
        verifier=verifier,
    )


def code_challenge(verifier: str) -> str:
    return _b64e(hashlib.sha256(verifier.encode("ascii")).digest())


def sign_transaction(tx: Transaction, *, now: float | None = None) -> str:
    issued = int(now if now is not None else time.time())
    payload = json.dumps(
        {"state": tx.state, "nonce": tx.nonce, "verifier": tx.verifier, "iat": issued},
        separators=(",", ":"),
    ).encode("utf-8")
    body = _b64e(payload)
    sig = hmac.new(settings.session_secret.encode("utf-8"), body.encode("ascii"), hashlib.sha256).digest()
    return f"{body}.{_b64e(sig)}"


def read_transaction(token: str | None, *, now: float | None = None) -> Transaction | None:
    if not token or "." not in token:
        return None
    body, sig_b64 = token.rsplit(".", 1)
    try:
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
        issued = int(payload["iat"])
        tx = Transaction(str(payload["state"]), str(payload["nonce"]), str(payload["verifier"]))
    except (KeyError, TypeError, ValueError):
        return None
    current = now if now is not None else time.time()
    if current - issued > _TX_MAX_AGE or issued > current + 60:
        return None
    return tx


def authorization_url(discovery: Discovery, tx: Transaction) -> str:
    query = urlencode({
        "client_id": settings.oidc_client_id,
        "redirect_uri": settings.oidc_redirect_uri,
        "response_type": "code",
        "scope": settings.oidc_scopes,
        "state": tx.state,
        "nonce": tx.nonce,
        "code_challenge": code_challenge(tx.verifier),
        "code_challenge_method": "S256",
    })
    return f"{discovery.authorization_endpoint}?{query}"


def fetch_jwks(uri: str, *, now: float | None = None, force: bool = False) -> dict:
    current = now if now is not None else time.time()
    cached = _jwks_cache.get(uri)
    if not force and cached is not None and cached[0] > current:
        return cached[1]
    try:
        response = httpx.get(uri, timeout=10.0, follow_redirects=True)
        response.raise_for_status()
        doc = response.json()
    except (httpx.HTTPError, ValueError) as exc:
        raise OidcUnavailable("OIDC JWKS 不可用") from exc
    if not isinstance(doc, dict) or not isinstance(doc.get("keys"), list):
        raise OidcInvalid("JWKS 格式不合法")
    _jwks_cache[uri] = (current + _JWKS_TTL, doc)
    return doc


def exchange_code(code: str, verifier: str, discovery: Discovery) -> str:
    data = {
        "grant_type": "authorization_code",
        "code": code,
        "redirect_uri": settings.oidc_redirect_uri,
        "client_id": settings.oidc_client_id,
        "code_verifier": verifier,
    }
    if settings.oidc_client_secret:
        data["client_secret"] = settings.oidc_client_secret
    try:
        response = httpx.post(discovery.token_endpoint, data=data, timeout=15.0)
        response.raise_for_status()
        body = response.json()
    except (httpx.HTTPError, ValueError) as exc:
        raise OidcUnavailable("OIDC token endpoint 不可用") from exc
    if not isinstance(body, dict):
        raise OidcInvalid("token 响应格式不合法")
    token = body.get("id_token")
    if not isinstance(token, str) or not token:
        raise OidcInvalid("token 响应缺少 id_token")
    return token


def decode_id_token(token: str, discovery: Discovery, nonce: str) -> dict:
    try:
        import jwt  # 延迟导入：session 模式不要求安装 oidc extra
    except ImportError as exc:  # pragma: no cover - 部署缺少 extra
        raise OidcUnavailable("未安装 oidc extra（PyJWT[crypto]）") from exc

    try:
        header = jwt.get_unverified_header(token)
        kid = header.get("kid")
        jwks = fetch_jwks(discovery.jwks_uri)
        jwk = _select_jwk(jwks, kid)
        if jwk is None:
            # IdP 轮换签名 key 时，缓存里的旧 JWKS 可能没有新 kid；强制刷新一次
            jwks = fetch_jwks(discovery.jwks_uri, force=True)
            jwk = _select_jwk(jwks, kid)
        if jwk is None:
            raise OidcInvalid("JWKS 未找到匹配 kid")
        signing_key = jwt.PyJWK(jwk).key
        payload = jwt.decode(
            token,
            signing_key,
            algorithms=["RS256", "ES256"],
            audience=settings.oidc_client_id,
            issuer=discovery.issuer,
            options={"require": ["exp", "iat", "aud", "iss"]},
        )
    except OidcInvalid:
        raise
    except (jwt.PyJWTError, ValueError, KeyError) as exc:
        raise OidcInvalid("ID Token 校验失败") from exc

    if not hmac.compare_digest(
        str(payload.get("nonce", "")).encode("utf-8"), nonce.encode("utf-8")
    ):
        raise OidcInvalid("nonce 不匹配")
    # 必须明确 true；缺失或字符串 "false" 都不能当已验证
    if payload.get("email_verified") is not True:
        raise OidcInvalid("email 未验证")
    if not payload.get("email"):
        raise OidcInvalid("ID Token 缺少 email")
    return payload


def _select_jwk(jwks: dict, kid: object) -> dict | None:
    keys = [
        item for item in jwks.get("keys", [])
        if isinstance(item, dict) and item.get("use", "sig") == "sig"
    ]
    if kid:
        return next((item for item in keys if item.get("kid") == kid), None)
    # 无 kid 时只在唯一候选时放行，避免拿到 enc/旧 key
    return keys[0] if len(keys) == 1 else None


__all__ = [
    "OIDC_TX_COOKIE",
    "Discovery",
    "OidcInvalid",
    "OidcUnavailable",
    "Transaction",
    "authorization_url",
    "code_challenge",
    "decode_id_token",
    "exchange_code",
    "fetch_jwks",
    "get_discovery",
    "new_transaction",
    "read_transaction",
    "reset_oidc_cache",
    "sign_transaction",
]
