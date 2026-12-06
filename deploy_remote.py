#!/usr/bin/env python3
"""Mac-to-Ubuntu deployment over an already trusted, key-authenticated SSH link."""

from __future__ import annotations

import argparse
import json
import os
import re
import shlex
import subprocess
import sys
import tarfile
import tempfile
import time
from pathlib import Path

SERVER_FILES = (
    "server.py",
    "chatgpt_auth.py",
    "configure_traefik.py",
    "bridge.py",
    "test_bridge.py",
    "screen-agent.service",
    "deploy_server.sh",
    "requirements-server.lock",
)


def retire_imported_credentials(path: Path, target: str) -> None:
    """After confirmed VM import, retain registration but remove local tokens."""
    record = json.loads(path.read_text())
    for name in ("access_token", "refresh_token", "id_token", "expires_at"):
        record.pop(name, None)
    record["refresh_owner"] = target
    fd, temporary = tempfile.mkstemp(prefix=".chatgpt-handoff-", dir=path.parent)
    try:
        with os.fdopen(fd, "w") as output:
            json.dump(record, output)
            output.flush()
            os.fsync(output.fileno())
        os.replace(temporary, path)
    finally:
        Path(temporary).unlink(missing_ok=True)


def run_ssh(
    options: list[str], target: str, command: list[str], *, timeout: int = 25, capture: bool = False
) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["ssh", *options, target, shlex.join(command)],
        check=True,
        timeout=timeout,
        text=True,
        capture_output=capture,
    )


def deploy(args) -> None:
    if not re.fullmatch(r"root@[a-zA-Z0-9][a-zA-Z0-9.-]*", args.target):
        raise ValueError("Target must be root@HOSTNAME or root@IP_ADDRESS")
    if not args.domain or not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9.-]*[a-zA-Z0-9]", args.domain):
        raise ValueError("Set DOMAIN to the HTTPS hostname or supply it as the first argument")
    proxy = getattr(args, "proxy", "nginx")
    for value in () if proxy == "traefik" else (args.certificate, args.private_key):
        if not value or not value.startswith("/") or any(c in value for c in "\r\n\x00"):
