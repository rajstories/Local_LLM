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
            result = subprocess.run(
                [
                    sys.executable,
                    "test_bridge.py",
                    "--env",
                    str(tmp_path / "absent.env"),
                    "--url",
                    f"http://127.0.0.1:{port}",
                    "--allow-loopback",
                ],
                cwd=ROOT,
                env=env,
                capture_output=True,
                text=True,
                timeout=30,
            )
            assert result.returncode == 0, result.stdout + result.stderr
            assert "1x1 JPEG bridge: HTTP 200" in result.stdout
            print(result.stdout)
        finally:
            server.terminate()
            try:
                server.wait(timeout=5)
            except subprocess.TimeoutExpired:
                server.kill()
                server.wait(timeout=5)


def test_real_tls_authenticated_jpeg(tmp_path):
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "localhost")])
    now = datetime.datetime.now(datetime.UTC)
    cert = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - datetime.timedelta(minutes=1))
        .not_valid_after(now + datetime.timedelta(hours=1))
        .add_extension(
            x509.SubjectAlternativeName([x509.IPAddress(ipaddress.ip_address("127.0.0.1"))]), critical=False
        )
        .add_extension(x509.BasicConstraints(ca=True, path_length=None), critical=True)
        .sign(key, hashes.SHA256())
    )
    cert_path, key_path = tmp_path / "test-cert.pem", tmp_path / "test-key.pem"
    cert_path.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    key_path.write_bytes(
        key.private_bytes(
            serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()
        )
    )
    key_path.chmod(0o600)
    with socket.socket() as reservation:
        reservation.bind(("127.0.0.1", 0))
        port = reservation.getsockname()[1]
    env = {
        **os.environ,
        "AGENT_SECRET": "a1" * 32,
        "VISION_PROVIDER": "ollama",
        "VISION_MODEL": "probe-only",
        "NONCE_DB": str(tmp_path / "tls-nonce.sqlite3"),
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
                "--ssl-certfile",
                str(cert_path),
                "--ssl-keyfile",
                str(key_path),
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

            async def check():
                context = ssl.create_default_context(cafile=str(cert_path))
                body = bytearray(synthetic_request().model_dump_json().encode())
                status, data, elapsed = await send_signed(
                    f"https://127.0.0.1:{port}",
                    bytes.fromhex("a1" * 32),
                    "/v1/screen",
                    body,
                    transport=httpx.AsyncHTTPTransport(verify=context),
                )
                assert status == 200 and json.loads(data)["ok"] and not body
                print(f"PASS real verified TLS JPEG: {elapsed:.1f} ms")
                # A default trust store must reject this private test certificate.
                try:
                    await send_signed(f"https://127.0.0.1:{port}", bytes.fromhex("a1" * 32), "/health")
                except httpx.ConnectError:
                    return
                raise AssertionError("Untrusted TLS certificate was accepted")

            asyncio.run(check())
        finally:
            server.terminate()
            try:
                server.wait(timeout=5)
            except subprocess.TimeoutExpired:
                server.kill()
                server.wait(timeout=5)
