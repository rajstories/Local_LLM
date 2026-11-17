import asyncio
import base64
import json
import time
from urllib.parse import urlencode

import httpx
import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa

from chatgpt_auth import (
    ISSUER,
    PLAN_SCOPE,
    AuthError,
    TokenStore,
    read_private,
    save_private,
    validate_callback,
    validate_identity,
)
from server import BridgeFault, Settings, VisionRouter
from test_bridge import synthetic_request


def credentials(path, **changes):
    record = {
        "client_id": "oaiapp_test",
        "subject": "user_test",
        "scopes": [PLAN_SCOPE],
        "access_token": "access-test",
        "refresh_token": "refresh-test",
        "expires_at": time.time() + 3600,
    }
    record.update(changes)
    save_private(path, record)
    return record


def test_callback_rejects_csrf_duplicate_parameters_and_swapped_account():
    query = {"state": "nonce", "code": "code", "client_id": "oaiapp_test"}
    path = "/auth/callback?" + urlencode(query)
    assert validate_callback(path, "nonce", None) == ("oaiapp_test", "code")
    assert (
        validate_callback("/auth/callback?state=nonce&code=code", "nonce", "oaiapp_test")[0] == "oaiapp_test"
    )
    for value, state, client in (
        (path, "wrong", None),
        (path + "&code=duplicate", "nonce", None),
        (path, "nonce", "oaiapp_other"),
        ("/auth/callback?state=nonce&error=access_denied", "nonce", None),
        ("/auth/callback?state=nonce&code=code", "nonce", None),
        (path.replace("/auth/callback", "/wrong"), "nonce", None),
    ):
        with pytest.raises(AuthError):
            validate_callback(value, state, client)


@pytest.mark.asyncio
async def test_id_token_signature_audience_nonce_and_expiry():
    private = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    public = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(private.public_key()))
    public["kid"] = "test-key"
    claims = {"sub": "user", "iss": ISSUER, "aud": "oaiapp_test", "nonce": "nonce", "exp": time.time() + 600}
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(lambda request: httpx.Response(200, json={"keys": [public]}))
    ) as client:
        token = jwt.encode(claims, private, algorithm="RS256", headers={"kid": "test-key"})
        assert (await validate_identity(client, token, "oaiapp_test", "nonce"))["sub"] == "user"
        for overrides in (
            {"aud": "other"},
            {"nonce": "other"},
            {"exp": time.time() - 60},
            {"iss": "https://evil.test"},
        ):
            token = jwt.encode(
                {**claims, **overrides}, private, algorithm="RS256", headers={"kid": "test-key"}
            )
            with pytest.raises(AuthError):
                await validate_identity(client, token, "oaiapp_test", "nonce")
        other = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        token = jwt.encode(claims, other, algorithm="RS256", headers={"kid": "test-key"})
        with pytest.raises(AuthError):
            await validate_identity(client, token, "oaiapp_test", "nonce")


def test_private_storage_rejects_permissions_and_symlink(tmp_path):
    path = tmp_path / "credentials.json"
    credentials(path)
    assert path.stat().st_mode & 0o777 == 0o600
    path.chmod(0o644)
    with pytest.raises(AuthError):
        read_private(path)
    path.chmod(0o600)
    alias = tmp_path / "link.json"
    alias.symlink_to(path)
    with pytest.raises(OSError):
        read_private(alias)


@pytest.mark.asyncio
async def test_concurrent_refresh_rotates_once_and_persists(tmp_path):
    path = tmp_path / "credentials.json"
    credentials(path, expires_at=0)
    calls = []

    async def handle(request):
        calls.append(request)
        assert (
            b"client_id=oaiapp_test" in request.content and b"refresh_token=refresh-test" in request.content
        )
        await asyncio.sleep(0.01)
        return httpx.Response(
            200,
            json={
                "access_token": "new-access",
                "refresh_token": "new-refresh",
                "expires_in": 3600,
                "token_type": "Bearer",
            },
        )

    store = TokenStore(path)
    async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
        tokens = await asyncio.gather(*(store.access_token(client) for _ in range(5)))
    assert tokens == ["new-access"] * 5 and len(calls) == 1
    assert read_private(path)["refresh_token"] == "new-refresh"


@pytest.mark.asyncio
async def test_missing_scope_never_calls_upstream_and_revocation_clears_tokens(tmp_path):
    path = tmp_path / "credentials.json"
    credentials(path, scopes=[])
    calls = []

    def handle(request):
        calls.append(request)
        return httpx.Response(400, json={"error": "invalid_grant"})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
        store = TokenStore(path)
        with pytest.raises(AuthError, match="not enabled"):
