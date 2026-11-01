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
        "https://test.example", SECRET, "/v1/screen", body, transport=transport
    )
    assert status == 200 and transport.calls == 3 and delays == [0.25, 0.5]
    assert not body
    transport = FailingConnect(consume=True)
    body = bytearray(b"private screenshot")
    with pytest.raises(httpx.WriteError):
        await bridge.send_signed("https://test.example", SECRET, "/v1/screen", body, transport=transport)
    assert transport.calls == 1 and not body


@pytest.mark.asyncio
async def test_whole_request_deadline_clears_body(monkeypatch):
    async def slow(request):
        await asyncio.sleep(1)
        return httpx.Response(200)

    monkeypatch.setattr(bridge, "NETWORK_DEADLINE", 0.02)
    body = bytearray(b"private screenshot")
    with pytest.raises(TimeoutError):
        await bridge.send_signed(
            "https://test.example", SECRET, "/v1/screen", body, transport=httpx.MockTransport(slow)
        )
    assert not body


@pytest.mark.asyncio
async def test_payload_freed_before_response_headers():
    body = bytearray(b"private screenshot")

    class InspectTransport(httpx.AsyncBaseTransport):
        async def handle_async_request(self, request):
            received = bytearray()
            async for chunk in request.stream:
                received.extend(chunk)
            assert received == b"private screenshot"
            assert not body
            return httpx.Response(200, json={"ok": True})

    await bridge.send_signed("https://test.example", SECRET, "/v1/screen", body, transport=InspectTransport())
