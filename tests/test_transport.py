import asyncio

import httpx
import pytest

import bridge

SECRET = bytes.fromhex("a1" * 32)


class FailingConnect(httpx.AsyncBaseTransport):
    def __init__(self, *, consume=False):
        self.consume = consume
        self.calls = 0

    async def handle_async_request(self, request):
        self.calls += 1
        if self.consume:
            async for _ in request.stream:
                break
            raise httpx.WriteError("partial send")
        if self.calls < 3:
            raise httpx.ConnectError("connection refused")
        async for _ in request.stream:
            continue
        return httpx.Response(200, json={"ok": True})


@pytest.mark.asyncio
async def test_connection_retry_and_partial_send_no_replay(monkeypatch):
    delays = []

    async def sleep(value):
        delays.append(value)

    monkeypatch.setattr(bridge.asyncio, "sleep", sleep)
    transport = FailingConnect()
    body = bytearray(b"private screenshot")
    status, _, _ = await bridge.send_signed(
