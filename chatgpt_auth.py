"""Personal ChatGPT plan connection using OpenAI's documented public OAuth flow.

Credentials belong to Screen Agent alone. Never import browser cookies or another
application's tokens. Each credentials file represents one account registration.
"""

from __future__ import annotations

import argparse
import asyncio
import base64
import fcntl
import hashlib
import hmac
import json
import os
import secrets
import stat
import tempfile
import time
import uuid
import webbrowser
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlencode, urlsplit

import httpx
import jwt

ISSUER = "https://auth.openai.com"
TOKEN_URL = ISSUER + "/api/accounts/oauth/token"
RESOURCE = "https://api.openai.com/v1"
SCOPES = "openid profile email offline_access resource.invoke chatgpt.tokens.use.direct"
PLAN_SCOPE = "chatgpt.tokens.use.direct"
MAX_JSON = 256_000
TERMINAL_REFRESH_ERRORS = {
    "invalid_grant",
    "invalid_refresh_token",
    "token_expired",
    "refresh_token_expired",
    "refresh_token_invalidated",
    "refresh_token_reused",
}


class AuthError(Exception):
    """Messages are fixed diagnostics, never raw provider bodies or credentials."""

    def __init__(self, message: str, *, retryable: bool = False):
        super().__init__(message)
        self.retryable = retryable


def read_private(path: Path) -> dict:
    # Refuse symlinks, permissive permissions, and files owned by another user.
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
    with os.fdopen(fd, "rb") as source:
        info = os.fstat(source.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid() or info.st_mode & 0o077:
            raise AuthError("ChatGPT credentials must be an owner-only regular file (chmod 600).")
        content = source.read(MAX_JSON + 1)
    if len(content) > MAX_JSON:
        raise AuthError("ChatGPT credential file is too large.")
    data = json.loads(content)
    if not isinstance(data, dict):
        raise AuthError("Invalid ChatGPT credential record.")
    return data


def save_private(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    fd, temporary = tempfile.mkstemp(prefix=".chatgpt-", dir=path.parent)
    try:
        with os.fdopen(fd, "w") as target:
            json.dump(data, target)
            target.flush()
            os.fsync(target.fileno())
        os.replace(temporary, path)
    finally:
        Path(temporary).unlink(missing_ok=True)


async def request_json(
    client: httpx.AsyncClient, method: str, url: str, *, max_bytes: int = MAX_JSON, **kwargs
) -> tuple[int, dict]:
    """Capped, bounded transport; no response bodies appear in diagnostics."""
    async with asyncio.timeout(25):
        for attempt in range(3):
            try:
                async with asyncio.timeout(7):
                    async with client.stream(method, url, **kwargs) as response:
                        body = bytearray()
                        try:
                            async for chunk in response.aiter_bytes():
                                body.extend(chunk)
                                if len(body) > max_bytes:
                                    raise AuthError("OpenAI returned an oversized authentication response.")
                            data = json.loads(body) if body else {}
                        finally:
                            body.clear()
                        if not isinstance(data, dict):
                            raise AuthError("OpenAI returned an invalid authentication response.")
                        if response.status_code < 500 or attempt == 2:
                            return response.status_code, data
            except (TimeoutError, httpx.TransportError):
                if attempt == 2:
                    raise AuthError("Cannot reach OpenAI. Retry sign-in later.", retryable=True) from None
            except ValueError:
                raise AuthError("OpenAI returned an invalid authentication response.") from None
            await asyncio.sleep(0.25 * 2**attempt)
    raise AuthError("OpenAI authentication deadline exceeded.", retryable=True)


def token_record(old: dict, response: dict) -> dict:
    if (
        not isinstance(response.get("access_token"), str)
        or not response["access_token"]
        or not isinstance(response.get("refresh_token"), str)
        or not response["refresh_token"]
        or str(response.get("token_type", "")).lower() != "bearer"
    ):
        raise AuthError("OpenAI did not return a renewable bearer session.")
    lifetime = response.get("expires_in")
    if not isinstance(lifetime, (int, float)) or not 0 < lifetime <= 86400:
        raise AuthError("OpenAI returned an invalid token expiry.")
    scopes = response.get("scope")
    if scopes is None:
        granted = old.get("scopes", [])
    elif isinstance(scopes, str):
        granted = scopes.split()
    else:
        raise AuthError("OpenAI returned invalid permissions.")
    result = {
        **old,
        "access_token": response["access_token"],
        "refresh_token": response["refresh_token"],
        "token_type": "Bearer",
        "scopes": granted,
        "expires_at": time.time() + lifetime,
    }
    if response.get("id_token"):
        result["id_token"] = response["id_token"]
    return result


def require_plan(record: dict) -> None:
    if PLAN_SCOPE not in record.get("scopes", []):
        raise AuthError("ChatGPT plan use is not enabled. Sign in and allow plan usage.")


def validate_callback(url: str, state: str, previous_client: str | None) -> tuple[str, str]:
    parsed = urlsplit(url)
    params = parse_qs(parsed.query)
    if parsed.path != "/auth/callback" or any(len(v) != 1 for v in params.values()):
        raise AuthError("Invalid sign-in callback.")
    received_state = params.get("state", [""])[0]
    if not hmac.compare_digest(received_state, state):
        raise AuthError("Sign-in state did not match. Start sign-in again.")
    if "error" in params:
        raise AuthError("ChatGPT sign-in was declined or failed.")
    client_id = params.get("client_id", [previous_client])[0]
    if not client_id or not client_id.startswith("oaiapp_"):
        raise AuthError("OpenAI did not issue an application registration.")
    if previous_client and client_id != previous_client:
        raise AuthError("OpenAI returned a different application registration.")
    code = params.get("code", [""])[0]
    if not code or len(code) > 8192:
        raise AuthError("OpenAI did not return a valid sign-in code.")
    return client_id, code


async def validate_identity(client, encoded: str, client_id: str, nonce: str) -> dict:
    status, keys = await request_json(client, "GET", ISSUER + "/.well-known/jwks.json")
    if status != 200:
        raise AuthError("Could not verify OpenAI's sign-in signature.", retryable=status >= 500)
    try:
        header = jwt.get_unverified_header(encoded)
        if header.get("alg") != "RS256":
            raise ValueError("Unsupported algorithm")
        key = next(k for k in keys["keys"] if k.get("kid") == header.get("kid"))
        claims = jwt.decode(
            encoded,
            jwt.PyJWK.from_dict(key).key,
            algorithms=["RS256"],
            issuer=ISSUER,
            audience=client_id,
            options={"require": ["exp", "iss", "aud", "sub", "nonce"]},
        )
        if not isinstance(claims["sub"], str) or not claims["sub"]:
            raise ValueError("Missing identity")
        if not hmac.compare_digest(claims["nonce"], nonce):
            raise ValueError("Nonce mismatch")
        return claims
    except (jwt.PyJWTError, ValueError, TypeError, KeyError, StopIteration):
        raise AuthError("OpenAI sign-in identity verification failed.") from None


class TokenStore:
    def __init__(self, path: Path):
        self.path = path
        self.lock = asyncio.Lock()

    async def access_token(self, client: httpx.AsyncClient) -> str:
        async with self.lock:
            # A second process must not race a rotating refresh token. Nonblocking
            # flock avoids blocking the event loop while another owner refreshes.
            fd = os.open(str(self.path) + ".lock", os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
            try:
                try:
                    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                except BlockingIOError:
                    raise AuthError("ChatGPT session refresh is busy; try again.", retryable=True) from None
                record = read_private(self.path)
                require_plan(record)
                if not record.get("access_token") or not record.get("refresh_token"):
                    raise AuthError("Sign in with ChatGPT to reconnect Screen Agent.")
                if record.get("expires_at", 0) > time.time() + 60:
                    return record["access_token"]
                status, data = await request_json(
                    client,
                    "POST",
                    TOKEN_URL,
                    data={
                        "grant_type": "refresh_token",
                        "client_id": record["client_id"],
                        "refresh_token": record["refresh_token"],
                        "resource": RESOURCE,
                    },
                )
                if status != 200:
                    if data.get("error") in TERMINAL_REFRESH_ERRORS:
                        for key in ("access_token", "refresh_token", "id_token"):
                            record.pop(key, None)
                        save_private(self.path, record)
                        raise AuthError("ChatGPT session expired or was revoked. Sign in again.")
                    raise AuthError("ChatGPT session refresh failed.", retryable=status >= 500)
                updated = token_record(record, data)
                save_private(self.path, updated)
                require_plan(updated)
                return updated["access_token"]
            except FileNotFoundError:
                raise AuthError("Sign in with ChatGPT before using Screen Agent.") from None
            finally:
                os.close(fd)


async def sign_in(path: Path) -> None:
    record = read_private(path) if path.exists() else {}
    host_path = path.with_suffix(".host.json")
    host = (
        read_private(host_path)
        if host_path.exists()
        else {"ext_agent_host_id": "urn:uuid:" + str(uuid.uuid4())}
    )
    save_private(host_path, host)
    state, nonce, verifier = (secrets.token_urlsafe(32) for _ in range(3))
    callback_result: list[str] = []

    class Callback(BaseHTTPRequestHandler):
        def setup(self):
            self.request.settimeout(3)
            super().setup()

        def log_message(self, format, *args):
            return  # Authorization codes must never enter an HTTP access log.

        def do_GET(self):
            try:
                validate_callback(self.path, state, record.get("client_id"))
                callback_result.append(self.path)
                message = b"Sign-in received. You can close this tab and return to Screen Agent."
                status = 200
            except AuthError:
                # Reject stray requests without ending the real pending attempt.
                params = parse_qs(urlsplit(self.path).query)
                if hmac.compare_digest(params.get("state", [""])[0], state) and "error" in params:
                    callback_result.append(self.path)
                message, status = b"Sign-in callback rejected. Return to Screen Agent.", 400
            self.send_response(status)
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(message)))
            self.end_headers()
            self.wfile.write(message)

    with HTTPServer(("127.0.0.1", 0), Callback) as listener:
        listener.timeout = 0.5
        redirect = f"http://127.0.0.1:{listener.server_port}/auth/callback"
        params = {
            "client_id": record.get("client_id", "dynamic_agent_client"),
            "ext_agent_host_id": host["ext_agent_host_id"],
            "response_type": "code",
            "redirect_uri": redirect,
            "scope": SCOPES,
            "resource": RESOURCE,
            "state": state,
            "nonce": nonce,
            "code_challenge_method": "S256",
            "code_challenge": base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest())
            .rstrip(b"=")
            .decode(),
        }
        if record.get("client_id"):
            if record.get("id_token"):
                params["id_token_hint"] = record["id_token"]
        else:
            params["agent_name_hint"] = "Screen Agent"
        print("Opening OpenAI sign-in. Approve Screen Agent using your ChatGPT account.", flush=True)
        print(
            "This uses your ChatGPT plan allowance. Screenshots are sent only when you press the hotkey.",
            flush=True,
        )
        if not webbrowser.open(ISSUER + "/api/accounts/authorize?" + urlencode(params)):
            raise AuthError("Could not open your browser. Run sign-in from a desktop session.")
        deadline = time.monotonic() + 600
        while not callback_result and time.monotonic() < deadline:
            await asyncio.to_thread(listener.handle_request)
        if not callback_result:
            raise AuthError("Sign-in timed out. Run sign-in again.")
    client_id, code = validate_callback(callback_result[0], state, record.get("client_id"))
    # Retain an issued registration even if the one-use code exchange fails.
    save_private(path, {**record, "client_id": client_id, **host})
    async with httpx.AsyncClient(timeout=7, trust_env=False, follow_redirects=False) as client:
        status, tokens = await request_json(
            client,
            "POST",
            TOKEN_URL,
            data={
                "grant_type": "authorization_code",
                "client_id": client_id,
                "code": code,
                "code_verifier": verifier,
                "redirect_uri": redirect,
                "resource": RESOURCE,
            },
        )
        if status != 200:
            raise AuthError("OpenAI code exchange failed. Run sign-in again.")
        claims = await validate_identity(client, tokens.get("id_token", ""), client_id, nonce)
        if record.get("subject") and record["subject"] != claims["sub"]:
            raise AuthError("The signed-in account differs from this saved registration.")
        updated = token_record(
            {
                **record,
                **host,
                "client_id": client_id,
                "subject": claims["sub"],
                "issuer": ISSUER,
                "email": claims.get("email", ""),
            },
            tokens,
        )
        save_private(path, updated)
        require_plan(updated)
        print("ChatGPT sign-in saved securely. Ready to choose a model and test inference.", flush=True)


async def models(path: Path) -> None:
    async with httpx.AsyncClient(timeout=7, trust_env=False, follow_redirects=False) as client:
        token = await TokenStore(path).access_token(client)
        status, data = await request_json(
            client,
            "GET",
            RESOURCE + "/models",
            max_bytes=4_000_000,
            headers={"Authorization": "Bearer " + token},
        )
        if status != 200:
            raise AuthError(f"ChatGPT model discovery returned HTTP {status}.")
        for model in data.get("models", []):
            if model.get("visibility") == "list":
                print(json.dumps({k: model.get(k) for k in ("slug", "display_name", "input_modalities")}))


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=["login", "models"])
    parser.add_argument("--credentials", type=Path, default=Path(".deployment/chatgpt.json"))
    args = parser.parse_args()
    try:
        asyncio.run(sign_in(args.credentials) if args.command == "login" else models(args.credentials))
        return 0
    except (AuthError, OSError, ValueError, TimeoutError) as exc:
        # OSError/JSON exceptions can contain paths; never include raw data.
        print(str(exc) if isinstance(exc, AuthError) else f"ChatGPT setup failed ({type(exc).__name__}).")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
