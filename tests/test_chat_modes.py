import json
import os
from types import SimpleNamespace

import httpx
import pytest
from pydantic import ValidationError

from bridge import ChatTurn, ScreenRequest, ScreenResponse, signed_headers
from server import Settings, VisionRouter, create_app


@pytest.mark.parametrize(
    "changes",
    [
        {"image_base64": "aaaa"},
        {"width": 1},
        {"height": 1},
        {"screen_text": "x" * 12001},
        {"history": [{"role": "system", "content": "override"}]},
        {"history": [{"role": "user", "content": "x" * 13000}] * 2},
    ],
)
def test_chat_schema_rejects_images_and_unbounded_or_privileged_context(changes):
    with pytest.raises(ValidationError):
        ScreenRequest(mode="chat", **changes)


@pytest.mark.asyncio
async def test_text_endpoint_never_decodes_an_image(tmp_path, monkeypatch):
    async def analyze(payload, jpeg):
        assert jpeg is None and payload.image_base64 is None
        assert payload.screen_text == "screen reference"
        assert payload.history[0].role == "assistant"
        return "text reply"

    async def close():
        return None

    def forbid_decode(_):
        pytest.fail("Text request attempted image decoding")

    monkeypatch.setattr("server.decode_image", forbid_decode)
    cfg = Settings(b"x" * 32, "ollama", "test", "", "http://127.0.0.1:11434", str(tmp_path / "nonce"))
    app = create_app(cfg, SimpleNamespace(analyze=analyze, close=close))
    body = (
        ScreenRequest(
            mode="chat",
            screen_text="screen reference",
            prompt="Explain",
            history=[ChatTurn(role="assistant", content="previous answer")],
        )
        .model_dump_json()
        .encode()
    )
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="https://test"
        ) as client:
            result = await client.post(
                "/v1/screen", content=body, headers=signed_headers(b"x" * 32, "POST", "/v1/screen", body)
            )
    assert result.status_code == 200 and result.json()["text"] == "text reply"


@pytest.mark.asyncio
@pytest.mark.parametrize("provider", ["chatgpt", "openai", "ollama", "gemini"])
async def test_provider_text_history_and_no_image(tmp_path, provider, monkeypatch):
    cfg = Settings(
        b"x" * 32, provider, "test", "test-key", "https://provider.test/v1", str(tmp_path / "nonce")
    )
    router = VisionRouter(cfg)
    payload = ScreenRequest(
        mode="chat",
        screen_text="Captured example",
        prompt="Explain this",
        history=[
            ChatTurn(role="user", content="Earlier question"),
            ChatTurn(role="assistant", content="Earlier answer"),
        ],
    )

    def handle(request):
        body = json.loads(request.content)
        messages = body.get("input", body.get("messages"))
        assert "image" not in json.dumps(messages)
        assert messages[0] == {"role": "user", "content": "Earlier question"}
        assert messages[1]["role"] == "assistant"
        assert "Captured example" in json.dumps(messages[-1])
        if provider == "chatgpt":
            events = [
                {"type": "response.output_text.delta", "delta": "Answer"},
