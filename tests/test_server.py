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
