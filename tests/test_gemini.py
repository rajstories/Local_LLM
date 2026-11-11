import pytest
from google.genai import errors, types

from bridge import ErrorCode
from server import BridgeFault, Settings, VisionRouter
from test_bridge import synthetic_request


@pytest.mark.asyncio
async def test_gemini_sdk_request_error_mapping_and_token_limit(tmp_path, monkeypatch):
    cfg = Settings(
        bytes.fromhex("a1" * 32),
        "gemini",
        "gemini-2.5-flash",
        "test-key",
        "https://unused.test",
        str(tmp_path / "nonce"),
    )
    router = VisionRouter(cfg)

    async def success(**kwargs):
        assert kwargs["model"] == "gemini-2.5-flash"
        assert kwargs["contents"][0].parts[1].inline_data.data == b"jpeg"
        assert kwargs["config"].max_output_tokens == 256
        return types.GenerateContentResponse(
            candidates=[
                types.Candidate(
                    content=types.Content(parts=[types.Part(text="A blue image.")]),
                    finish_reason=types.FinishReason.STOP,
                )
            ]
        )

    try:
        monkeypatch.setattr(router.genai.aio.models, "generate_content", success)
        assert await router.once(synthetic_request(), b"jpeg") == "A blue image."
