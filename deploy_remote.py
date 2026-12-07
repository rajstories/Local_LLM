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
            raise ValueError("Supply absolute VPS paths for TLS_FULLCHAIN and TLS_PRIVATE_KEY")
    if not args.env_file:
        raise ValueError("Supply SERVER_ENV_FILE pointing to your private local server dotenv file")
    env_file = Path(args.env_file).expanduser().resolve(strict=True)
    if env_file.stat().st_mode & 0o077:
        raise ValueError("Server dotenv file must be private: chmod 600 the file")
    credentials = getattr(args, "chatgpt_credentials", None)
    if credentials:
        credentials = Path(credentials).expanduser().resolve(strict=True)
        if credentials.stat().st_mode & 0o077:
            raise ValueError("ChatGPT credentials must have mode 600")
        if proxy != "traefik":
            raise ValueError("Automated ChatGPT credential import currently requires --proxy traefik")
        record = json.loads(credentials.read_text())
        if not all(record.get(field) for field in ("access_token", "refresh_token", "client_id")):
            raise ValueError(
                "No local ChatGPT session to import; omit --chatgpt-credentials after deployment"
            )
    options = [
        "-o",
        "BatchMode=yes",
        "-o",
        "StrictHostKeyChecking=yes",
        "-o",
        "ConnectTimeout=8",
        "-o",
        "ConnectionAttempts=1",
        "-o",
        "ServerAliveInterval=5",
        "-o",
        "ServerAliveCountMax=3",
    ]
    if args.ssh_key:
        identity = Path(args.ssh_key).expanduser().resolve(strict=True)
        options += ["-i", str(identity), "-o", "IdentitiesOnly=yes"]
    source = Path(__file__).resolve().parent
    for name in SERVER_FILES:
        if not (source / name).is_file():
            raise ValueError(f"Missing deployment file: {name}")
    # Retry only the read-only connection preflight. Never automatically replay
    # an interrupted installer: its remote outcome may be unknown.
    for attempt in range(3):
        try:
            run_ssh(options, args.target, ["true"], capture=True)
            break
        except (subprocess.CalledProcessError, subprocess.TimeoutExpired):
            if attempt == 2:
                raise
            time.sleep(0.25 * 2**attempt)
    stage = run_ssh(
        options, args.target, ["mktemp", "-d", "/tmp/screen-agent.XXXXXXXXXX"], capture=True
    ).stdout.strip()
    if not re.fullmatch(r"/tmp/screen-agent\.[a-zA-Z0-9]{10}", stage):
        raise ValueError("Remote staging path was not valid")
    try:
        with tempfile.TemporaryDirectory(prefix="screen-agent-upload-") as temporary:
            archive = Path(temporary) / "payload.tar.gz"
            with tarfile.open(archive, "w:gz") as bundle:
                for name in SERVER_FILES:
                    bundle.add(source / name, arcname=name)
                bundle.add(env_file, arcname="server.env")
                if credentials:
                    bundle.add(credentials, arcname="chatgpt.json")
            archive.chmod(0o600)
            subprocess.run(
                ["scp", *options, str(archive), f"{args.target}:{stage}/payload.tar.gz"],
                check=True,
                timeout=25,
            )
        run_ssh(options, args.target, ["tar", "-xzf", f"{stage}/payload.tar.gz", "-C", stage])
        # SSH keepalives cap a dead connection. The remote OS/package install may
        # legitimately run for minutes; application HTTP calls remain capped at 25s.
        installer_args = (
            ["--traefik", args.domain, f"{stage}/server.env", f"{stage}/chatgpt.json" if credentials else "-"]
            if proxy == "traefik"
            else [args.domain, args.certificate, args.private_key, f"{stage}/server.env"]
        )
        run_ssh(
            options,
            args.target,
            [
                "bash",
                f"{stage}/deploy_server.sh",
                *installer_args,
            ],
            timeout=1800,
        )
        run_ssh(options, args.target, ["systemctl", "is-active", "screen-agent.service"])
        run_ssh(options, args.target, ["journalctl", "-u", "screen-agent.service", "-n", "20", "--no-pager"])
        if credentials:
            retire_imported_credentials(credentials, args.target)
    finally:
        try:
            run_ssh(options, args.target, ["rm", "-rf", "--", stage])
        except (subprocess.CalledProcessError, subprocess.TimeoutExpired):
            print(
                f"Remote staging cleanup failed; remove {stage} on the VPS (it contains credentials).",
                file=sys.stderr,
            )


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("domain", nargs="?", default=os.getenv("DOMAIN"))
    parser.add_argument("certificate", nargs="?", default=os.getenv("TLS_FULLCHAIN"))
    parser.add_argument("private_key", nargs="?", default=os.getenv("TLS_PRIVATE_KEY"))
    parser.add_argument("env_file", nargs="?", default=os.getenv("SERVER_ENV_FILE"))
    parser.add_argument("--target", default=os.getenv("VPS_TARGET", "root@200.141.3.170"))
    parser.add_argument("--ssh-key", default=os.getenv("VPS_SSH_KEY"))
    parser.add_argument("--proxy", choices=["nginx", "traefik"], default="nginx")
    parser.add_argument("--chatgpt-credentials")
    args = parser.parse_args()
    try:
        deploy(args)
        return 0
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        if isinstance(exc, subprocess.CalledProcessError) and exc.stderr:
            print(exc.stderr.strip(), file=sys.stderr)
        print(f"Deployment failed: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
