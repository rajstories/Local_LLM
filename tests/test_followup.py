import argparse
import json
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

import configure_traefik
import deploy_remote
import test_bridge
from bridge import ScreenResponse
from server import Settings


def test_requested_model_is_default(monkeypatch, tmp_path):
    monkeypatch.setenv("AGENT_ENV_FILE", str(tmp_path / "missing"))
    monkeypatch.setenv("AGENT_SECRET", "a1" * 32)
    monkeypatch.setenv("VISION_PROVIDER", "gemini")
    monkeypatch.setenv("GEMINI_API_KEY", "test-key")
    monkeypatch.delenv("VISION_MODEL", raising=False)
    assert Settings.load().model == "gemini-2.5-flash"
    monkeypatch.setenv("VISION_MODEL", "gemini-2.5-flash-lite")
    assert Settings.load().model == "gemini-2.5-flash-lite"


@pytest.mark.asyncio
@pytest.mark.parametrize("latency,success", [(1999, True), (2000, False)])
async def test_enforced_latency_threshold(monkeypatch, latency, success):
    monkeypatch.setenv("AGENT_SECRET", "a1" * 32)

    async def send(url, secret, path, body=None, **kwargs):
        if path == "/health":
            return 200, b'{"status":"ready"}', 1
        payload = json.loads(body)
        body.clear()
        result = ScreenResponse(ok=True, request_id=payload["request_id"], text="accepted", provider="probe")
        return 200, result.model_dump_json().encode(), latency

    monkeypatch.setattr(test_bridge, "send_signed", send)
    args = SimpleNamespace(
        url="https://bridge.test", allow_loopback=False, live=False, text=False, max_latency_ms=2000
    )
    if success:
        await test_bridge.verify(args)
    else:
        with pytest.raises(RuntimeError, match="Latency threshold exceeded"):
            await test_bridge.verify(args)


def test_remote_deployment_scopes_upload_and_cleans_staging(monkeypatch, tmp_path):
    import tarfile

    env_file = tmp_path / "server.env"
    env_file.write_text("AGENT_SECRET=test-fixture\n")
    env_file.chmod(0o600)
    operations = []

    def ssh(options, target, command, **kwargs):
        assert target == "root@200.141.3.170"
        assert "StrictHostKeyChecking=yes" in options
        operations.append(command)
        return subprocess.CompletedProcess(command, 0, stdout="/tmp/screen-agent.abcdefghij\n")

    def scp(command, **kwargs):
        assert command[0] == "scp"
        with tarfile.open(Path(command[-2])) as bundle:
            assert set(bundle.getnames()) == {*deploy_remote.SERVER_FILES, "server.env"}
        return subprocess.CompletedProcess(command, 0)

    monkeypatch.setattr(deploy_remote, "run_ssh", ssh)
    monkeypatch.setattr(deploy_remote.subprocess, "run", scp)
    deploy_remote.deploy(
        argparse.Namespace(
            target="root@200.141.3.170",
            domain="agent.example.com",
            certificate="/etc/tls/fullchain.pem",
            private_key="/etc/tls/key.pem",
            env_file=str(env_file),
            ssh_key=None,
        )
    )
    assert ["systemctl", "is-active", "screen-agent.service"] in operations
    assert operations[-1] == ["rm", "-rf", "--", "/tmp/screen-agent.abcdefghij"]


def test_traefik_route_preserves_existing_proxy(monkeypatch):
    commands = []
    proxy = {
        "HostConfig": {"NetworkMode": "host"},
        "Config": {
            "Cmd": [
                "--providers.docker=true",
                "--certificatesresolvers.letsencrypt.acme.httpchallenge=true",
                "--entrypoints.websecure.address=:443",
            ]
        },
        "Image": "sha256:test-image",
    }

    def docker(*args, **kwargs):
        commands.append(args)
        return SimpleNamespace(stdout=json.dumps([proxy]) if args[0] == "inspect" else "")

    monkeypatch.setattr(configure_traefik, "docker", docker)
    configure_traefik.configure("agent.example.com", "existing-proxy")
    run = commands[-1]
    assert run[:2] == ("run", "-d")
    assert "--network" in run and "none" in run
    assert run[-2:] == ("sha256:test-image", "infinity")
    assert "traefik.http.services.screen-agent.loadbalancer.server.url=http://127.0.0.1:8765" in run
    assert not any(c[0] in {"restart", "stop", "rm", "pull"} for c in commands)


def test_traefik_rejects_injection_and_wrong_network(monkeypatch):
    with pytest.raises(ValueError):
        configure_traefik.route_labels("example.com`) || Host(`evil.test")
    monkeypatch.setattr(
        configure_traefik,
        "docker",
        lambda *args: SimpleNamespace(stdout=json.dumps([{"HostConfig": {"NetworkMode": "bridge"}}])),
    )
    with pytest.raises(ValueError, match="host network"):
        configure_traefik.configure("agent.example.com", "existing-proxy")


def test_handoff_retains_registration_without_duplicate_refresh_tokens(tmp_path):
    path = tmp_path / "chatgpt.json"
    path.write_text(
        json.dumps(
            {
                "client_id": "oaiapp_test",
                "subject": "user",
                "access_token": "secret",
                "refresh_token": "refresh-secret",
                "id_token": "id-secret",
                "expires_at": 3600,
            }
        )
    )
    path.chmod(0o600)
    deploy_remote.retire_imported_credentials(path, "root@vps")
    result = json.loads(path.read_text())
    assert result == {"client_id": "oaiapp_test", "subject": "user", "refresh_owner": "root@vps"}
    assert path.stat().st_mode & 0o777 == 0o600
