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

        async def quota(**kwargs):
            raise errors.ClientError(429, {"error": {"message": "sensitive upstream detail"}})

        monkeypatch.setattr(router.genai.aio.models, "generate_content", quota)
        with pytest.raises(BridgeFault) as failure:
            await router.once(synthetic_request(), b"jpeg")
        assert failure.value.code == ErrorCode.DEVICE_BUSY and failure.value.retryable
        assert "sensitive" not in str(failure.value)

        async def truncated(**kwargs):
            return types.GenerateContentResponse(
                candidates=[types.Candidate(finish_reason=types.FinishReason.MAX_TOKENS)]
            )

        monkeypatch.setattr(router.genai.aio.models, "generate_content", truncated)
        with pytest.raises(BridgeFault) as failure:
            await router.once(synthetic_request(), b"jpeg")
        assert failure.value.code == ErrorCode.TOKEN_LIMIT_EXCEEDED
    finally:
        await router.close()


def test_provider_keys_are_isolated(monkeypatch, tmp_path):
    monkeypatch.setenv("AGENT_ENV_FILE", str(tmp_path / "absent"))
    monkeypatch.setenv("AGENT_SECRET", "a1" * 32)
    monkeypatch.setenv("VISION_PROVIDER", "ollama")
    monkeypatch.setenv("VISION_MODEL", "test")
    monkeypatch.setenv("OPENAI_API_KEY", "must-not-reach-ollama")
    monkeypatch.delenv("OLLAMA_API_KEY", raising=False)
    assert Settings.load().api_key == ""
