#!/usr/bin/env python3
"""Real socket/TLS smoke test. Default probes authentication and JPEG validation.

--live additionally invokes the configured paid/local vision model. A transport
probe never pretends to test inference; provider failure causes a nonzero exit.
"""

from __future__ import annotations

import argparse
import asyncio
import base64
import io
import json
import os
import sys

from dotenv import load_dotenv
from PIL import Image

from bridge import ChatTurn, ScreenRequest, ScreenResponse, secret_bytes, send_signed


def synthetic_request(*, live: bool = False) -> ScreenRequest:
    with Image.new("RGB", (1, 1), (100, 150, 200)) as image, io.BytesIO() as output:
        image.save(output, format="JPEG", quality=72)
        encoded = base64.b64encode(output.getvalue()).decode("ascii")
    return ScreenRequest(
        mode="analyze" if live else "probe",
        image_base64=encoded,
        width=1,
        height=1,
        prompt="Describe the dominant color in a few words.",
        max_output_tokens=256,
    )


async def verify(args) -> None:
    secret = secret_bytes(os.environ["AGENT_SECRET"])
    url = args.url or os.environ["AGENT_URL"]
    status, data, elapsed = await send_signed(url, secret, "/health", allow_loopback=args.allow_loopback)
    if status != 200 or json.loads(data).get("status") != "ready":
        raise RuntimeError(f"Health probe failed: HTTP {status}")
    transport_label = "HTTPS/TLS" if url.startswith("https://") else "HTTP loopback"
    print(f"PASS authenticated {transport_label} health: HTTP 200, {elapsed:.1f} ms")
    for live in [False, True] if args.live else [False]:
        payload = synthetic_request(live=live)
        request_id = payload.request_id
        body = bytearray(payload.model_dump_json().encode("utf-8"))
        wire_bytes = len(body)
        del payload
        status, data, elapsed = await send_signed(
            url, secret, "/v1/screen", body, allow_loopback=args.allow_loopback
        )
        result = ScreenResponse.model_validate_json(data)
        if status != 200 or not result.ok or not result.text or result.request_id != request_id:
            raise RuntimeError(
                f"{'Inference' if live else 'JPEG'} probe failed: HTTP {status}, {result.error}: {result.message}"
            )
        if not live and result.provider != "probe":
            raise RuntimeError("Probe unexpectedly invoked inference")
        if body:
            raise RuntimeError("Transport retained serialized screenshot bytes")
        print(
            f"PASS {'live inference' if live else '1x1 JPEG bridge'}: HTTP 200, {wire_bytes} bytes, "
            f"round trip {elapsed:.1f} ms, server {result.elapsed_ms:.1f} ms"
        )
        if args.max_latency_ms is not None and elapsed >= args.max_latency_ms:
            raise RuntimeError(
