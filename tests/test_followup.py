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
