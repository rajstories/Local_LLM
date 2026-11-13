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
