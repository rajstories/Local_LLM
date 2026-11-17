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
