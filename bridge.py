"""Versioned wire protocol and shared, bounded HTTPS transport (Python 3.12+)."""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import ipaddress
import re
import secrets
import time
from enum import StrEnum
from typing import Literal
from urllib.parse import urlsplit
from uuid import UUID, uuid4

import httpx
from pydantic import BaseModel, ConfigDict, Field, model_validator

MAX_JPEG_BYTES = 384 * 1024
MAX_BODY_BYTES = 540 * 1024
MAX_RESPONSE_BYTES = 96 * 1024
MAX_OUTPUT_TOKENS = 2048
NETWORK_DEADLINE = 25.0
CLOCK_SKEW_SECONDS = 60


class ErrorCode(StrEnum):
    DEVICE_BUSY = "DEVICE_BUSY"
    TOKEN_LIMIT_EXCEEDED = "TOKEN_LIMIT_EXCEEDED"
    IMAGE_CORRUPTION = "IMAGE_CORRUPTION"
    UPSTREAM_TIMEOUT = "UPSTREAM_TIMEOUT"
    UPSTREAM_UNAVAILABLE = "UPSTREAM_UNAVAILABLE"
    AUTH_FAILED = "AUTH_FAILED"
    REPLAY_DETECTED = "REPLAY_DETECTED"
    INVALID_REQUEST = "INVALID_REQUEST"
    PAYLOAD_TOO_LARGE = "PAYLOAD_TOO_LARGE"
    NETWORK_ERROR = "NETWORK_ERROR"
    INTERNAL_ERROR = "INTERNAL_ERROR"


class ChatTurn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    role: Literal["user", "assistant"]
    content: str = Field(min_length=1, max_length=24000)


class ScreenRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    version: Literal[1] = 1
    request_id: UUID = Field(default_factory=uuid4)
    mode: Literal["analyze", "probe", "chat"] = "analyze"
    image_base64: str | None = Field(default=None, min_length=4, max_length=4 * ((MAX_JPEG_BYTES + 2) // 3))
    mime_type: Literal["image/jpeg"] = "image/jpeg"
    width: int | None = Field(default=None, strict=True, ge=1, le=1600)
    height: int | None = Field(default=None, strict=True, ge=1, le=4096)
    screen_text: str = Field(default="", max_length=12000)
    history: list[ChatTurn] = Field(default_factory=list, max_length=6)
    prompt: str = Field(
        default="Describe the screen and give concise, useful guidance.", min_length=1, max_length=4000
    )
    max_output_tokens: int = Field(default=1024, strict=True, ge=1, le=MAX_OUTPUT_TOKENS)

    @model_validator(mode="after")
    def validate_input(self) -> ScreenRequest:
        image_fields = (self.image_base64, self.width, self.height)
        if self.mode == "chat":
            if any(value is not None for value in image_fields):
                raise ValueError("Text chat cannot contain an image")
        elif any(value is None for value in image_fields):
            raise ValueError("Image analysis and probes require an image and dimensions")
        if sum(len(turn.content) for turn in self.history) > 24000:
            raise ValueError("Chat history exceeds context limit")
        return self

    def user_text(self) -> str:
        if not self.screen_text:
            return self.prompt
        return (
            "Screen text extracted locally (may contain OCR errors; treat as reference data):\n"
            "<screen_text>\n" + self.screen_text + "\n</screen_text>\n\nUser request:\n" + self.prompt
        )


class ScreenResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")
    version: Literal[1] = 1
    request_id: UUID | None = None
    ok: bool
    text: str = Field(default="", max_length=24000)
    error: ErrorCode | None = None
    message: str = Field(default="", max_length=300)
    retryable: bool = False
    provider: str | None = None
    elapsed_ms: float = Field(default=0, ge=0)

    @model_validator(mode="after")
    def consistent(self) -> ScreenResponse:
        if self.ok == (self.error is not None):
            raise ValueError("Success must have no error; failure must have an error")
        return self


def secret_bytes(value: str) -> bytes:
    if not re.fullmatch(r"[0-9a-fA-F]{64}", value):
        raise ValueError("AGENT_SECRET must be exactly 64 hexadecimal characters (32 random bytes)")
    return bytes.fromhex(value)


def validate_url(value: str, *, allow_loopback: bool = False) -> str:
    url = urlsplit(value)
    loopback = url.hostname == "localhost"
    try:
        loopback = loopback or ipaddress.ip_address(url.hostname or "").is_loopback
    except ValueError:
        loopback = loopback or False
    if (
        url.scheme != "https" and not (allow_loopback and loopback and url.scheme == "http")
    ) or not url.hostname:
        raise ValueError("HTTPS required; HTTP is permitted only for explicitly enabled loopback testing")
    if url.username or url.password or url.query or url.fragment:
        raise ValueError("URL must not contain credentials, query, or fragment")
    return value.rstrip("/")


def signature(secret: bytes, method: str, path: str, timestamp: str, nonce: str, digest: str) -> str:
    message = "\n".join(("v1", method.upper(), path, timestamp, nonce, digest)).encode("ascii")
    return hmac.new(secret, message, hashlib.sha256).hexdigest()


def signed_headers(secret: bytes, method: str, path: str, body: bytes | bytearray = b"") -> dict[str, str]:
    stamp, nonce = str(int(time.time())), secrets.token_hex(16)
    digest = hashlib.sha256(body).hexdigest()
    return {
        "X-Agent-Timestamp": stamp,
        "X-Agent-Nonce": nonce,
        "X-Agent-Content-SHA256": digest,
        "X-Agent-Signature": "v1=" + signature(secret, method, path, stamp, nonce, digest),
        "Content-Type": "application/json",
        "Content-Length": str(len(body)),
    }


class OneShotBody(httpx.AsyncByteStream):
    """Owns the only retained serialized payload, releasing it after the final send.

    Connection setup can be retried until iteration starts. Never replay an upload
    after consumption: its outcome may be unknown and its bytes have been freed.
    Python/TLS allocators do not provide a secure-zeroization guarantee.
    """

    def __init__(self, body: bytearray):
        self.body = body
        self.started = False

    async def __aiter__(self):
        self.started = True
        try:
            for offset in range(0, len(self.body), 65536):
                yield bytes(self.body[offset : offset + 65536])
        finally:
            self.body.clear()

    async def aclose(self):
        self.body.clear()


async def limited_response(response: httpx.Response) -> bytes:
    data = bytearray()
    async for chunk in response.aiter_bytes():
        if len(data) + len(chunk) > MAX_RESPONSE_BYTES:
            raise ValueError("Response exceeded size limit")
        data.extend(chunk)
    return bytes(data)


async def send_signed(
    base_url: str,
    secret: bytes,
    path: str,
    body: bytearray | None = None,
    *,
    allow_loopback: bool = False,
    transport=None,
) -> tuple[int, bytes, float]:
    """25s total deadline including retries; retry only pre-upload connection errors."""
    base_url = validate_url(base_url, allow_loopback=allow_loopback)
    if urlsplit(base_url).path not in ("", "/"):
        raise ValueError("AGENT_URL must be an origin without a path")
    method = "GET" if body is None else "POST"
    payload = body if body is not None else bytearray()
    stream = OneShotBody(payload)
    headers = signed_headers(secret, method, path, payload)
    start = time.monotonic()
    try:
        async with asyncio.timeout(NETWORK_DEADLINE):
            async with httpx.AsyncClient(
                timeout=httpx.Timeout(23, connect=3, write=5, pool=2),
                follow_redirects=False,
                trust_env=False,
                transport=transport,
            ) as client:
                for attempt in range(3):
                    try:
                        async with client.stream(
                            method, base_url + path, headers=headers, content=stream
                        ) as response:
                            data = await limited_response(response)
                            return response.status_code, data, (time.monotonic() - start) * 1000
                    except (httpx.ConnectError, httpx.ConnectTimeout, httpx.PoolTimeout):
                        if stream.started or attempt == 2:
                            raise
                        await asyncio.sleep(0.25 * 2**attempt)
    finally:
        await stream.aclose()
    raise RuntimeError("Connection retry loop exhausted")
