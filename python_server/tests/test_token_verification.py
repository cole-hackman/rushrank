"""Token verification: what `verify_token` and `get_current_user` accept.

Every protected request passes through these two functions. Tokens here are
signed with keys made in the test, and the key set is served by a stand-in for
the Supabase endpoint, so nothing is mocked inside `auth` itself.
"""

from __future__ import annotations

import time

import ecdsa
import httpx
import pytest
import rsa
from fastapi import HTTPException
from fastapi.security import HTTPAuthorizationCredentials
from jose import jwk, jwt
from starlette.requests import Request

from python_server import auth

_RealAsyncClient = httpx.AsyncClient


def _keypair(kid: str) -> tuple[str, dict]:
    """A new ES256 signing key (PEM) and its public JWK."""
    pem = ecdsa.SigningKey.generate(curve=ecdsa.NIST256p).to_pem().decode()
    public = jwk.construct(pem, "ES256").public_key().to_dict()
    return pem, {**public, "kid": kid, "use": "sig"}


def _token(pem: str, kid: str | None = "key-1", **claims) -> str:
    payload = {"sub": "user-1", "email": "member@test.local", "exp": int(time.time()) + 600, **claims}
    headers = {"kid": kid} if kid else {}
    return jwt.encode(payload, pem, algorithm="ES256", headers=headers)


class KeyServer:
    """Serves whatever key set it currently holds, and counts the requests."""

    def __init__(self, *jwks: dict):
        self.keys = list(jwks)
        self.requests = 0

    url = "https://auth.example.invalid/auth/v1/keys"

    def __call__(self, request: httpx.Request) -> httpx.Response:
        assert str(request.url) == self.url, request.url
        self.requests += 1
        return httpx.Response(200, json={"keys": self.keys})


@pytest.fixture
def signing(monkeypatch):
    """One trusted key, published at the configured key set URL."""
    pem, public = _keypair("key-1")
    server = KeyServer(public)
    monkeypatch.setenv("SUPABASE_URL", "https://auth.example.invalid")
    monkeypatch.delenv("SUPABASE_JWKS_URL", raising=False)
    monkeypatch.delenv("SUPABASE_JWT_SECRET", raising=False)
    monkeypatch.setattr(auth, "_jwks_cache", None)
    monkeypatch.setattr(
        auth.httpx, "AsyncClient",
        lambda **kw: _RealAsyncClient(transport=httpx.MockTransport(server), **kw),
    )
    return pem, server


async def _rejected(token: str) -> int:
    with pytest.raises(HTTPException) as refused:
        await auth.verify_token(token)
    return refused.value.status_code


async def test_a_token_signed_by_the_published_key_is_accepted(signing):
    pem, server = signing

    payload = await auth.verify_token(_token(pem))

    assert payload["sub"] == "user-1"
    assert payload["email"] == "member@test.local"
    # The key set is fetched once and then reused.
    await auth.verify_token(_token(pem))
    assert server.requests == 1


async def test_an_expired_token_is_rejected(signing):
    pem, _ = signing
    assert await _rejected(_token(pem, exp=int(time.time()) - 60)) == 401


async def test_a_token_signed_by_another_key_is_rejected(signing):
    """Same key id, different key: the signature is what counts."""
    forger_pem, _ = _keypair("key-1")
    assert await _rejected(_token(forger_pem)) == 401


async def test_a_tampered_payload_is_rejected(signing):
    pem, _ = signing
    header, _, signature = _token(pem).split(".")
    _, other_payload, _ = _token(pem, sub="someone-else").split(".")
    assert await _rejected(f"{header}.{other_payload}.{signature}") == 401


async def test_an_unknown_key_id_is_rejected(signing):
    stranger_pem, _ = _keypair("key-9")
    assert await _rejected(_token(stranger_pem, kid="key-9")) == 401


async def test_a_token_without_a_key_id_is_rejected(signing):
    pem, _ = signing
    assert await _rejected(_token(pem, kid=None)) == 401


async def test_an_unsigned_token_is_rejected(signing):
    """`alg: none` must never verify, whatever the claims say."""
    header = "eyJhbGciOiJub25lIiwidHlwIjoiSldUIiwia2lkIjoia2V5LTEifQ"  # {"alg":"none","typ":"JWT","kid":"key-1"}
    _, payload, _ = _token(signing[0]).split(".")
    assert await _rejected(f"{header}.{payload}.") == 401


async def test_garbage_is_rejected(signing):
    assert await _rejected("not-a-token") == 401


async def test_a_rotated_key_is_picked_up(signing):
    """After Supabase rotates keys, the next token names a key we have not seen."""
    old_pem, server = signing
    await auth.verify_token(_token(old_pem))

    new_pem, new_public = _keypair("key-2")
    server.keys = [new_public]

    payload = await auth.verify_token(_token(new_pem, kid="key-2"))
    assert payload["sub"] == "user-1"


async def test_the_key_set_url_can_be_overridden(signing, monkeypatch):
    pem, server = signing
    server.url = "https://auth.example.invalid/custom/jwks.json"
    monkeypatch.setenv("SUPABASE_JWKS_URL", server.url)

    assert (await auth.verify_token(_token(pem)))["sub"] == "user-1"


async def test_an_rsa_signed_token_is_accepted(signing):
    """Older Supabase projects sign with RS256."""
    _, server = signing
    public, private = rsa.newkeys(1024)
    pem = private.save_pkcs1().decode()
    server.keys = [{**jwk.construct(pem, "RS256").public_key().to_dict(), "kid": "rsa-1"}]
    claims = {"sub": "user-1", "exp": int(time.time()) + 600}

    good = jwt.encode(claims, pem, algorithm="RS256", headers={"kid": "rsa-1"})
    assert (await auth.verify_token(good))["sub"] == "user-1"

    _, other_private = rsa.newkeys(1024)
    forged = jwt.encode(
        claims, other_private.save_pkcs1().decode(), algorithm="RS256", headers={"kid": "rsa-1"}
    )
    assert await _rejected(forged) == 401


async def test_a_shared_secret_token_is_accepted_only_with_the_right_secret(signing, monkeypatch):
    monkeypatch.setenv("SUPABASE_JWT_SECRET", "right-secret")
    claims = {"sub": "user-1", "exp": int(time.time()) + 600}

    good = jwt.encode(claims, "right-secret", algorithm="HS256")
    assert (await auth.verify_token(good))["sub"] == "user-1"

    bad = jwt.encode(claims, "wrong-secret", algorithm="HS256")
    assert await _rejected(bad) == 401


def _request(method: str = "GET") -> Request:
    return Request({"type": "http", "method": method, "path": "/api/v1/me", "headers": []})


def _bearer(token: str) -> HTTPAuthorizationCredentials:
    return HTTPAuthorizationCredentials(scheme="Bearer", credentials=token)


async def test_current_user_comes_from_the_token(signing):
    pem, _ = signing

    user = await auth.get_current_user(_request(), _bearer(_token(pem)))

    assert user["user_id"] == "user-1"
    assert user["email"] == "member@test.local"


async def test_a_token_without_a_subject_is_not_a_user(signing):
    pem, _ = signing
    token = jwt.encode(
        {"email": "member@test.local", "exp": int(time.time()) + 600},
        pem, algorithm="ES256", headers={"kid": "key-1"},
    )

    with pytest.raises(HTTPException) as refused:
        await auth.get_current_user(_request(), _bearer(token))
    assert refused.value.status_code == 401


async def test_no_credentials_is_not_a_user():
    with pytest.raises(HTTPException) as refused:
        await auth.get_current_user(_request(), None)
    assert refused.value.status_code == 401


async def test_optional_auth_treats_a_bad_token_as_signed_out(signing):
    forger_pem, _ = _keypair("key-1")

    assert await auth.get_optional_user(_request(), None) is None
    assert await auth.get_optional_user(_request(), _bearer(_token(forger_pem))) is None
