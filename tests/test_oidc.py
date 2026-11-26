"""OIDC：discovery、state/PKCE、ID Token 验签、回调映射。"""
from __future__ import annotations

import json
import time
from urllib.parse import parse_qs, urlparse

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa

from app.api import auth as auth_api
from app.core import oidc
from app.core.config import settings
from app.core.oidc import Discovery, OidcInvalid, OidcUnavailable

ISSUER = "https://idp.example.test"
CLIENT_ID = "zhixing-test"


@pytest.fixture()
def rsa_key():
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    jwk = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(key.public_key()))
    jwk.update({"kid": "kid-1", "use": "sig", "alg": "RS256"})
    return key, jwk


@pytest.fixture()
def discovery():
    return Discovery(
        issuer=ISSUER,
        authorization_endpoint=f"{ISSUER}/authorize",
        token_endpoint=f"{ISSUER}/token",
        jwks_uri=f"{ISSUER}/jwks",
    )


@pytest.fixture(autouse=True)
def _oidc_settings(monkeypatch):
    monkeypatch.setattr(settings, "oidc_issuer", ISSUER)
    monkeypatch.setattr(settings, "oidc_client_id", CLIENT_ID)
    monkeypatch.setattr(settings, "oidc_redirect_uri", "http://testserver/api/v1/auth/oidc/callback")
    monkeypatch.setattr(settings, "oidc_client_secret", "")
    monkeypatch.setattr(settings, "session_secret", "oidc-test-secret-" + "x" * 24)
    oidc.reset_oidc_cache()


def _token(rsa_key, nonce: str, **overrides) -> str:
    key, _jwk = rsa_key
    now = int(time.time())
    payload = {
        "iss": ISSUER,
        "aud": CLIENT_ID,
        "sub": "idp-user-1",
        "email": "manager@example.com",
        "email_verified": True,
        "nonce": nonce,
        "iat": now,
        "exp": now + 300,
    }
    payload.update(overrides)
    return jwt.encode(payload, key, algorithm="RS256", headers={"kid": "kid-1"})


def test_discovery_rejects_wrong_issuer(monkeypatch):
    class Response:
        def raise_for_status(self):
            return None

        def json(self):
            return {
                "issuer": "https://evil.example",
                "authorization_endpoint": "https://evil/authorize",
                "token_endpoint": "https://evil/token",
                "jwks_uri": "https://evil/jwks",
            }

    monkeypatch.setattr(oidc.httpx, "get", lambda *args, **kwargs: Response())
    with pytest.raises(OidcInvalid):
        oidc.get_discovery()


def test_discovery_keeps_raw_issuer_with_trailing_slash(monkeypatch):
    raw = ISSUER + "/"

    class Response:
        def raise_for_status(self):
            return None

        def json(self):
            return {
                "issuer": raw,
                "authorization_endpoint": f"{raw}authorize",
                "token_endpoint": f"{raw}token",
                "jwks_uri": f"{raw}jwks",
            }

    monkeypatch.setattr(settings, "oidc_issuer", raw)
    monkeypatch.setattr(oidc.httpx, "get", lambda *args, **kwargs: Response())
    assert oidc.get_discovery().issuer == raw


def test_transaction_sign_tamper_expiry():
    tx = oidc.new_transaction()
    value = oidc.sign_transaction(tx, now=1000)
    restored = oidc.read_transaction(value, now=1000)
    assert restored == tx
    assert oidc.read_transaction(value + "x", now=1000) is None
    assert oidc.read_transaction(value, now=1000 + 301) is None
    assert oidc.code_challenge(tx.verifier) != tx.verifier
    assert oidc.authorization_url(
        Discovery(ISSUER, f"{ISSUER}/authorize", f"{ISSUER}/token", f"{ISSUER}/jwks"), tx
    ).startswith(f"{ISSUER}/authorize?")


class _TokenResponse:
    def raise_for_status(self):
        return None

    def json(self):
        return {"id_token": "signed-token"}


def test_exchange_code_posts_pkce_and_parses_token(monkeypatch, discovery):
    calls = []

    def fake_post(url, data, timeout):
        calls.append((url, data, timeout))
        return _TokenResponse()

    monkeypatch.setattr(oidc.httpx, "post", fake_post)
    assert oidc.exchange_code("code-1", "verifier-1", discovery) == "signed-token"
    assert calls[0][0] == discovery.token_endpoint
    assert calls[0][1]["code_verifier"] == "verifier-1"
    assert calls[0][1]["redirect_uri"] == settings.oidc_redirect_uri


def test_id_token_verify_and_claim_failures(rsa_key, discovery, monkeypatch):
    _key, jwk = rsa_key
    monkeypatch.setattr(oidc, "fetch_jwks", lambda _uri: {"keys": [jwk]})
    token = _token(rsa_key, "nonce-1")
    claims = oidc.decode_id_token(token, discovery, "nonce-1")
    assert claims["email"] == "manager@example.com"

    with pytest.raises(OidcInvalid):
        oidc.decode_id_token(token, discovery, "wrong-nonce")
    with pytest.raises(OidcInvalid):
        oidc.decode_id_token(_token(rsa_key, "nonce-1", aud="other"), discovery, "nonce-1")
    with pytest.raises(OidcInvalid):
        oidc.decode_id_token(_token(rsa_key, "nonce-1", iss="https://evil"), discovery, "nonce-1")
    with pytest.raises(OidcInvalid):
        oidc.decode_id_token(_token(rsa_key, "nonce-1", email_verified=False), discovery, "nonce-1")
    with pytest.raises(OidcInvalid):
        oidc.decode_id_token(_token(rsa_key, "nonce-1", email_verified=None), discovery, "nonce-1")
    with pytest.raises(OidcInvalid):
        oidc.decode_id_token(_token(rsa_key, "nonce-1", email_verified="false"), discovery, "nonce-1")


def test_oidc_login_endpoint_redirects_with_pkce_and_state(client, monkeypatch, discovery):
    monkeypatch.setattr(settings, "auth_mode", "oidc")
    monkeypatch.setattr(auth_api, "get_discovery", lambda: discovery)

    response = client.get("/api/v1/auth/oidc/login", follow_redirects=False)
    assert response.status_code == 302
    location = response.headers["location"]
    query = parse_qs(urlparse(location).query)
    assert query["state"]
    assert query["nonce"]
    assert query["code_challenge_method"] == ["S256"]
    assert query["code_challenge"]
    assert oidc.OIDC_TX_COOKIE in response.cookies


def test_oidc_callback_maps_existing_user_and_sets_session(client, monkeypatch, discovery):
    monkeypatch.setattr(settings, "auth_mode", "oidc")
    monkeypatch.setattr(auth_api, "get_discovery", lambda: discovery)
    monkeypatch.setattr(auth_api, "exchange_code", lambda code, verifier, disc: "fake-id-token")
    monkeypatch.setattr(
        auth_api, "decode_id_token",
        lambda token, disc, nonce: {"email": "manager@example.com", "email_verified": True},
    )

    login = client.get("/api/v1/auth/oidc/login", follow_redirects=False)
    state = parse_qs(urlparse(login.headers["location"]).query)["state"][0]
    callback = client.get(
        f"/api/v1/auth/oidc/callback?code=abc&state={state}",
        follow_redirects=False,
    )
    assert callback.status_code == 302
    assert callback.headers["location"] == "/"
    assert client.get("/api/v1/me").status_code == 200


def test_oidc_callback_unknown_email_does_not_create_user(client, monkeypatch, discovery):
    monkeypatch.setattr(settings, "auth_mode", "oidc")
    monkeypatch.setattr(auth_api, "get_discovery", lambda: discovery)
    monkeypatch.setattr(auth_api, "exchange_code", lambda code, verifier, disc: "fake-id-token")
    monkeypatch.setattr(
        auth_api, "decode_id_token",
        lambda token, disc, nonce: {"email": "nobody@example.com", "email_verified": True},
    )

    login = client.get("/api/v1/auth/oidc/login", follow_redirects=False)
    state = parse_qs(urlparse(login.headers["location"]).query)["state"][0]
    callback = client.get(
        f"/api/v1/auth/oidc/callback?code=abc&state={state}",
        follow_redirects=False,
    )
    assert callback.status_code == 302
    assert "oidc_user_not_found" in callback.headers["location"]


def test_oidc_callback_rejects_state_mismatch(client, monkeypatch, discovery):
    monkeypatch.setattr(settings, "auth_mode", "oidc")
    monkeypatch.setattr(auth_api, "get_discovery", lambda: discovery)
    client.get("/api/v1/auth/oidc/login", follow_redirects=False)
    callback = client.get(
        "/api/v1/auth/oidc/callback?code=abc&state=wrong",
        follow_redirects=False,
    )
    assert callback.status_code == 302
    assert "oidc_failed" in callback.headers["location"]


def test_oidc_callback_non_ascii_state_is_302_not_500(client, monkeypatch, discovery):
    monkeypatch.setattr(settings, "auth_mode", "oidc")
    monkeypatch.setattr(auth_api, "get_discovery", lambda: discovery)
    client.get("/api/v1/auth/oidc/login", follow_redirects=False)
    callback = client.get(
        "/api/v1/auth/oidc/callback?code=abc&state=%E4%B8%AD%E6%96%87",
        follow_redirects=False,
    )
    assert callback.status_code == 302
    assert "oidc_failed" in callback.headers["location"]


def test_local_password_login_disabled_in_oidc_mode(client, monkeypatch):
    monkeypatch.setattr(settings, "auth_mode", "oidc")
    response = client.post(
        "/api/v1/auth/login",
        json={"email": "manager@example.com", "password": settings.demo_password},
    )
    assert response.status_code == 400


def test_oidc_unavailable_redirects_to_login_error(client, monkeypatch):
    monkeypatch.setattr(settings, "auth_mode", "oidc")

    def boom():
        raise OidcUnavailable("down")

    monkeypatch.setattr(auth_api, "get_discovery", boom)
    response = client.get("/api/v1/auth/oidc/login", follow_redirects=False)
    assert response.status_code == 302
    assert "oidc_unavailable" in response.headers["location"]
