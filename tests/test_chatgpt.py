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
            await store.access_token(client)
        assert not calls
        credentials(path, expires_at=0)
        with pytest.raises(AuthError, match="revoked"):
            await store.access_token(client)
        record = read_private(path)
        assert "access_token" not in record and "refresh_token" not in record
        assert record["client_id"] == "oaiapp_test"


class SplitStream(httpx.AsyncByteStream):
    def __init__(self, content):
        self.content = content

    async def __aiter__(self):
        for start in range(0, len(self.content), 7):
            yield self.content[start : start + 7]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "terminal,expected",
    [
        ({"type": "response.completed"}, "success"),
        ({"type": "response.incomplete"}, "TOKEN_LIMIT_EXCEEDED"),
        (
            {
                "type": "response.failed",
                "response": {"error": {"code": "subscription_sharing_usage_limit_exceeded"}},
            },
            "DEVICE_BUSY",
        ),
        (None, "UPSTREAM_UNAVAILABLE"),
    ],
)
async def test_responses_stream_requires_completion_and_preserves_usage_failure(tmp_path, terminal, expected):
    path = tmp_path / "credentials.json"
    credentials(path)
    cfg = Settings(
        b"x" * 32,
        "chatgpt",
        "test-model",
        "",
        "https://api.openai.com/v1",
        str(tmp_path / "nonces"),
        chatgpt_credentials=str(path),
    )
    router = VisionRouter(cfg)
    await router.http.aclose()
    calls = []

    def handle(request):
        calls.append(request)
        assert str(request.url) == "https://api.openai.com/v1/responses"
        assert request.headers["Authorization"] == "Bearer access-test"
        body = json.loads(request.content)
        assert body["store"] is False and body["stream"] is True
        assert body["reasoning"] == {"effort": "low"}
        assert "max_output_tokens" not in body
        assert body["input"][0]["content"][1]["image_url"].startswith("data:image/jpeg;base64,")
        events = [{"type": "response.output_text.delta", "delta": "A blue test image."}]
        if terminal:
            events.append(terminal)
        content = "".join("data: " + json.dumps(e) + "\r\n\r\n" for e in events).encode()
        return httpx.Response(200, stream=SplitStream(content))

    router.http = httpx.AsyncClient(transport=httpx.MockTransport(handle))
    payload = synthetic_request(live=True)
    jpeg = base64.b64decode(payload.image_base64)
    try:
        if expected == "success":
            assert await router.once(payload, jpeg) == "A blue test image."
        else:
            with pytest.raises(BridgeFault) as error:
                await router.once(payload, jpeg)
            assert error.value.code.value == expected
            if expected == "DEVICE_BUSY":
                assert error.value.retryable is False
                with pytest.raises(BridgeFault):
                    await router.once(payload, jpeg)
                assert len(calls) == 1
    finally:
        await router.close()


def test_chatgpt_settings_need_no_api_key_and_prevent_token_exfiltration(monkeypatch, tmp_path):
    monkeypatch.setenv("AGENT_ENV_FILE", str(tmp_path / "absent"))
    monkeypatch.setenv("AGENT_SECRET", "a1" * 32)
    monkeypatch.setenv("VISION_PROVIDER", "chatgpt")
    monkeypatch.setenv("VISION_MODEL", "test-model")
    monkeypatch.setenv("CHATGPT_CREDENTIALS_FILE", str(tmp_path / "credentials.json"))
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    assert Settings.load().api_key == ""
    monkeypatch.setenv("VISION_BASE_URL", "https://evil.test/v1")
    with pytest.raises(ValueError, match="only be sent"):
        Settings.load()
