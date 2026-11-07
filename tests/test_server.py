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
