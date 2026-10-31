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
                f"Latency threshold exceeded: {elapsed:.1f} ms >= {args.max_latency_ms:.1f} ms"
            )
    if args.text:
        history = []
        for prompt in (
            "What is the sample code in the screen text? Reply with only that code.",
            "Repeat the code from our previous exchange. Reply with only that code.",
        ):
            payload = ScreenRequest(
                mode="chat",
                screen_text="Synthetic screen reference: sample code BRIDGE42." if not history else "",
                prompt=prompt,
                history=history,
                max_output_tokens=256,
            )
            body = bytearray(payload.model_dump_json(exclude_none=True).encode("utf-8"))
            wire_bytes = len(body)
            status, data, elapsed = await send_signed(
                url, secret, "/v1/screen", body, allow_loopback=args.allow_loopback
            )
            result = ScreenResponse.model_validate_json(data)
            if (
                status != 200
                or not result.ok
                or result.request_id != payload.request_id
                or "BRIDGE42" not in result.text
            ):
                raise RuntimeError(f"Text/context probe failed: HTTP {status}, {result.error}")
            if body:
                raise RuntimeError("Transport retained serialized text bytes")
            history.extend(
                [ChatTurn(role="user", content=prompt), ChatTurn(role="assistant", content=result.text)]
            )
            print(f"PASS live text/context: HTTP 200, {wire_bytes} bytes, round trip {elapsed:.1f} ms")
            if args.max_latency_ms is not None and elapsed >= args.max_latency_ms:
                raise RuntimeError(f"Text latency threshold exceeded: {elapsed:.1f} ms")
    print(
        "PASS: transport and JPEG validation"
        + (
            " plus live inference."
            if args.live or args.text
            else ". Inference was not invoked; use --live to verify it."
        )
    )


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--env", default=".env", help="dotenv file holding AGENT_SECRET and optionally AGENT_URL"
    )
    parser.add_argument("--url", "--remote-url", dest="url", help="HTTPS origin; otherwise use AGENT_URL")
    parser.add_argument(
        "--allow-loopback", action="store_true", help="Allow HTTP only on loopback for local diagnostics"
    )
    parser.add_argument("--live", action="store_true", help="Also invoke the configured vision provider")
    parser.add_argument("--text", action="store_true", help="Also test text-only inference and chat context")
    parser.add_argument(
        "--max-latency-ms",
        type=float,
        help="Fail if a JPEG/inference round trip meets or exceeds this threshold",
    )
    args = parser.parse_args()
    if args.max_latency_ms is not None and not 0 < args.max_latency_ms <= 25000:
        parser.error("--max-latency-ms must be greater than zero and at most 25000")
    load_dotenv(args.env, override=False)
    try:
        asyncio.run(verify(args))
        return 0
    except Exception as exc:
        # No tracebacks: a transport exception can retain a request body/API URL.
        print(
            f"FAIL {type(exc).__name__}: "
            + (
                str(exc)
                if isinstance(exc, (RuntimeError, ValueError, KeyError))
                else "Network or TLS failure; check URL, certificate, and connectivity."
            ),
            file=sys.stderr,
        )
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
