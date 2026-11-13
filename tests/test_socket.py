"""Real loopback socket integration; never invokes a model or captures a screen."""

import asyncio
import datetime
import ipaddress
import json
import os
import socket
import ssl
import subprocess
import sys
import time
from pathlib import Path

import httpx
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import NameOID

from bridge import send_signed
from test_bridge import synthetic_request

ROOT = Path(__file__).resolve().parents[1]


def test_real_uvicorn_and_cli_probe(tmp_path):
    with socket.socket() as reservation:
        reservation.bind(("127.0.0.1", 0))
        port = reservation.getsockname()[1]
    env = {
        **os.environ,
        "AGENT_SECRET": "a1" * 32,
        "VISION_PROVIDER": "ollama",
        "VISION_MODEL": "probe-only",
        "NONCE_DB": str(tmp_path / "nonce.sqlite3"),
        "AGENT_ENV_FILE": str(tmp_path / "absent.env"),
    }
    with (tmp_path / "server.log").open("w+") as log:
        server = subprocess.Popen(
            [
                sys.executable,
                "-m",
                "uvicorn",
                "server:app",
                "--host",
                "127.0.0.1",
                "--port",
                str(port),
                "--no-access-log",
            ],
            cwd=ROOT,
            env=env,
            stdout=log,
            stderr=log,
        )
        try:
            for attempt in range(6):
                try:
                    with socket.create_connection(("127.0.0.1", port), timeout=0.5):
                        break
                except OSError:
                    if server.poll() is not None:
                        log.seek(0)
                        raise AssertionError(log.read()) from None
                    time.sleep(min(0.1 * 2**attempt, 1))
