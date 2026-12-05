"""Add Screen Agent to an existing host-network Traefik without restarting it."""

from __future__ import annotations

import argparse
import json
import re
import subprocess


def docker(*args: str, capture: bool = True):
    return subprocess.run(["docker", *args], check=True, capture_output=capture, text=True, timeout=25)


def route_labels(domain: str) -> dict[str, str]:
    if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9.-]*[a-zA-Z0-9]", domain) or "." not in domain:
        raise ValueError("Invalid TLS hostname")
    return {
        "com.screenagent.managed": "true",
        "traefik.enable": "true",
        "traefik.http.routers.screen-agent.rule": f"Host(`{domain}`) && (Path(`/health`) || Path(`/v1/screen`))",
        "traefik.http.routers.screen-agent.entrypoints": "websecure",
        "traefik.http.routers.screen-agent.tls": "true",
        "traefik.http.routers.screen-agent.tls.certresolver": "letsencrypt",
        "traefik.http.routers.screen-agent.service": "screen-agent",
        "traefik.http.routers.screen-agent.middlewares": "screen-agent-rate,screen-agent-inflight",
        "traefik.http.routers.screen-agent.observability.accesslogs": "false",
        "traefik.http.routers.screen-agent.observability.tracing": "false",
        "traefik.http.services.screen-agent.loadbalancer.server.url": "http://127.0.0.1:8765",
        "traefik.http.middlewares.screen-agent-rate.ratelimit.average": "2",
        "traefik.http.middlewares.screen-agent-rate.ratelimit.burst": "4",
        "traefik.http.middlewares.screen-agent-inflight.inflightreq.amount": "4",
    }


def configure(domain: str, proxy: str) -> None:
    labels = route_labels(domain)
    info = json.loads(docker("inspect", proxy).stdout)[0]
    if info["HostConfig"]["NetworkMode"] != "host":
        raise ValueError("This integration requires existing Traefik in host network mode")
    arguments = info["Config"].get("Cmd") or []
    for required in (
        "--providers.docker=true",
        "--certificatesresolvers.letsencrypt.acme.httpchallenge=true",
        "--entrypoints.websecure.address=:443",
    ):
        if required not in arguments:
            raise ValueError("Existing Traefik lacks the expected Docker/HTTPS/ACME configuration")
    # Reuse the installed immutable image ID; never pull or upgrade the user's proxy.
    image = info["Image"]
    name = "screen-agent-route"
    existing = docker("ps", "-aq", "--filter", f"name=^/{name}$").stdout.strip()
    if existing:
        old = json.loads(docker("inspect", name).stdout)[0]
