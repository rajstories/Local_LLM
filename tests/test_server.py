from __future__ import annotations

import asyncio
import base64
import hashlib
import io
import json
import time

import httpx
import pytest
import pytest_asyncio
from PIL import Image

import bridge
from bridge import ErrorCode, ScreenResponse, signature, signed_headers
from server import BridgeFault, Settings, VisionRouter, create_app
from test_bridge import synthetic_request

SECRET = bytes.fromhex("a1" * 32)


class FakeVision:
    def __init__(self):
        self.calls = 0
        self.fault = None
        self.wait = None

    async def analyze(self, payload, jpeg):
        self.calls += 1
        assert jpeg.startswith(b"\xff\xd8")
        assert not payload.image_base64
        if self.wait:
            await self.wait.wait()
        if self.fault:
            raise self.fault
        return "A blue test image."

    async def close(self):
        self.wait = None


@pytest_asyncio.fixture
async def harness(tmp_path):
    cfg = Settings(
        SECRET,
        "ollama",
        "test-vision",
        "",
        "http://127.0.0.1:11434",
        str(tmp_path / "nonce.sqlite3"),
        concurrency=1,
    )
    vision = FakeVision()
    app = create_app(cfg, vision)
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="https://bridge.test"
        ) as client:
            yield client, vision, app


async def post(client, *, live=False, changes=None, headers=None):
    values = synthetic_request(live=live).model_dump(mode="json")
    values.update(changes or {})
    body = json.dumps(values).encode()
    return await client.post(
        "/v1/screen", content=body, headers=headers or signed_headers(SECRET, "POST", "/v1/screen", body)
    )


@pytest.mark.asyncio
async def test_health_and_probe_and_inference(harness):
    client, vision, _ = harness
    health = await client.get("/health", headers=signed_headers(SECRET, "GET", "/health"))
    assert health.status_code == 200
    result = await post(client)
    assert result.status_code == 200
    assert ScreenResponse.model_validate(result.json()).provider == "probe"
    assert vision.calls == 0
    result = await post(client, live=True)
    assert result.status_code == 200 and result.json()["text"] == "A blue test image."
    assert vision.calls == 1


@pytest.mark.asyncio
async def test_authentication_tampering_and_replay(harness):
    client, _, _ = harness
    assert (await client.get("/health")).status_code == 401
    assert (await client.get("/docs")).status_code == 404
    body = synthetic_request().model_dump_json().encode()
    headers = signed_headers(SECRET, "POST", "/v1/screen", body)
    assert (await client.post("/v1/screen", content=body + b" ", headers=headers)).status_code == 401
    assert (await client.post("/v1/screen", content=body, headers=headers)).status_code == 200
    replay = await client.post("/v1/screen", content=body, headers=headers)
    assert replay.status_code == 409 and replay.json()["error"] == "REPLAY_DETECTED"
    wrong = signed_headers(b"x" * 32, "POST", "/v1/screen", body)
    assert (await client.post("/v1/screen", content=body, headers=wrong)).status_code == 401
    expired = signed_headers(SECRET, "POST", "/v1/screen", body)
    expired["X-Agent-Timestamp"] = str(int(time.time()) - 120)
    expired["X-Agent-Signature"] = "v1=" + signature(
        SECRET,
        "POST",
        "/v1/screen",
        expired["X-Agent-Timestamp"],
        expired["X-Agent-Nonce"],
        expired["X-Agent-Content-SHA256"],
    )
    assert (await client.post("/v1/screen", content=body, headers=expired)).status_code == 401


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "changes,code,status",
    [
        ({"image_base64": "!!!!"}, "IMAGE_CORRUPTION", 400),
        ({"width": 2}, "IMAGE_CORRUPTION", 400),
        ({"max_output_tokens": 2049}, "TOKEN_LIMIT_EXCEEDED", 422),
        ({"max_output_tokens": "20"}, "TOKEN_LIMIT_EXCEEDED", 422),
        ({"extra": True}, "INVALID_REQUEST", 422),
        ({"width": 1601}, "INVALID_REQUEST", 422),
    ],
)
async def test_schema_and_corruption(harness, changes, code, status):
    client, vision, _ = harness
    result = await post(client, changes=changes)
    assert result.status_code == status and result.json()["error"] == code
    assert vision.calls == 0
    assert "image_base64" not in result.text


@pytest.mark.asyncio
async def test_non_jpeg_and_truncated_jpeg(harness):
    client, _, _ = harness
    with Image.new("RGB", (1, 1)) as img, io.BytesIO() as output:
        img.save(output, "PNG")
        encoded = base64.b64encode(output.getvalue()).decode()
    assert (await post(client, changes={"image_base64": encoded})).json()["error"] == "IMAGE_CORRUPTION"
    jpeg = base64.b64decode(synthetic_request().image_base64)[:-20]
    assert (await post(client, changes={"image_base64": base64.b64encode(jpeg).decode()})).status_code == 400


@pytest.mark.asyncio
async def test_body_limit_including_chunked(harness):
    client, _, _ = harness
    body = b"x" * (bridge.MAX_BODY_BYTES + 1)
    headers = signed_headers(SECRET, "POST", "/v1/screen", body)
    assert (await client.post("/v1/screen", content=body, headers=headers)).status_code == 413
    headers.pop("Content-Length")

    async def chunks():
        yield body[:100]
        yield body[100:]

    result = await client.post("/v1/screen", content=chunks(), headers=headers)
    assert result.status_code == 413


@pytest.mark.asyncio
async def test_busy_no_queue_and_slot_release(harness):
    client, vision, app = harness
    vision.wait = asyncio.Event()
    pending = asyncio.create_task(post(client, live=True))
    for _ in range(200):
        if vision.calls:
            break
        await asyncio.sleep(0.005)
    assert vision.calls == 1
    busy = await post(client, live=True)
    assert busy.status_code == 429 and busy.json()["error"] == "DEVICE_BUSY"
    vision.wait.set()
    assert (await pending).status_code == 200
    assert app.state.slots.qsize() == 1
    assert (await post(client)).status_code == 200


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "fault,code,status",
    [
        (TimeoutError(), "UPSTREAM_TIMEOUT", 504),
        (
            BridgeFault(ErrorCode.UPSTREAM_UNAVAILABLE, "Provider unavailable", 502),
            "UPSTREAM_UNAVAILABLE",
            502,
        ),
        (RuntimeError("sensitive internal detail"), "INTERNAL_ERROR", 500),
    ],
)
async def test_fallthrough(harness, fault, code, status):
    client, vision, app = harness
    vision.fault = fault
    result = await post(client, live=True)
    assert result.status_code == status and result.json()["error"] == code
    assert "sensitive" not in result.text
    assert app.state.slots.qsize() == 1


@pytest.mark.asyncio
async def test_transport_releases_body(harness):
    _, _, app = harness
    body = bytearray(synthetic_request().model_dump_json().encode())
    status, raw, _ = await bridge.send_signed(
        "https://bridge.test", SECRET, "/v1/screen", body, transport=httpx.ASGITransport(app=app)
    )
    assert status == 200 and json.loads(raw)["ok"]
    assert body == bytearray()


@pytest.mark.asyncio
async def test_persistent_replay(tmp_path):
    from server import NonceStore

    path = str(tmp_path / "nonces.sqlite3")
    NonceStore(path).claim("nonce", int(time.time()))
    with pytest.raises(BridgeFault, match="already used"):
        NonceStore(path).claim("nonce", int(time.time()))


@pytest.mark.asyncio
async def test_provider_backoff_timeout_and_recovery(tmp_path, monkeypatch):
    cfg = Settings(
        SECRET, "ollama", "test", "", "http://127.0.0.1:11434", str(tmp_path / "nonce"), upstream_timeout=0.02
    )
    router = VisionRouter(cfg)
    calls, sleeps = [], []
    real_sleep = asyncio.sleep

    async def once(payload, jpeg):
        calls.append(1)
        if len(calls) < 3:
            raise httpx.ConnectError("connection failed")
        return "recovered"

    async def sleep(delay):
        sleeps.append(delay)

    monkeypatch.setattr(router, "once", once)
    monkeypatch.setattr("server.asyncio.sleep", sleep)
    try:
        assert await router.analyze(synthetic_request(), b"jpeg") == "recovered"
        assert len(calls) == 3 and sleeps == [0.25, 0.5]

        async def slow(payload, jpeg):
            await real_sleep(1)

        monkeypatch.setattr(router, "once", slow)
        with pytest.raises(BridgeFault) as failure:
            await router.analyze(synthetic_request(), b"jpeg")
        assert failure.value.code == ErrorCode.UPSTREAM_TIMEOUT
    finally:
        await router.close()


@pytest.mark.asyncio
@pytest.mark.parametrize("provider", ["openai", "ollama"])
async def test_provider_wire_and_token_limit(tmp_path, provider):
    cfg = Settings(
        SECRET, provider, "vision-test", "test-key", "https://provider.test/v1", str(tmp_path / "nonce")
    )
    router = VisionRouter(cfg)
    await router.http.aclose()

    def handler(request):
        values = json.loads(request.content)
        assert values["model"] == "vision-test"
        if provider == "openai":
            assert values["messages"][0]["content"][1]["image_url"]["url"].startswith(
                "data:image/jpeg;base64,"
            )
            return httpx.Response(
                200, json={"choices": [{"message": {"content": "partial"}, "finish_reason": "length"}]}
            )
        assert values["messages"][0]["images"] and values["stream"] is False
        return httpx.Response(200, json={"message": {"content": "partial"}, "done_reason": "length"})

    router.http = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    try:
        with pytest.raises(BridgeFault) as fault:
            await router.once(synthetic_request(), b"jpeg")
        assert fault.value.code == ErrorCode.TOKEN_LIMIT_EXCEEDED
    finally:
        await router.close()


def test_url_and_secret_validation():
    for url in ("http://example.com", "https://user:pw@example.com", "https://example.com?a=1"):
        with pytest.raises(ValueError):
            bridge.validate_url(url)
    assert bridge.validate_url("http://127.0.0.1:8765", allow_loopback=True)
    with pytest.raises(ValueError):
        bridge.secret_bytes("weak")
    assert (
        hashlib.sha256(b"").hexdigest() == signed_headers(SECRET, "GET", "/health")["X-Agent-Content-SHA256"]
    )
