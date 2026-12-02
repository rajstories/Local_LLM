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
                {"type": "response.completed"},
            ]
            return httpx.Response(200, content="".join("data: " + json.dumps(e) + "\n\n" for e in events))
        if provider == "openai":
            return httpx.Response(200, json={"choices": [{"message": {"content": "Answer"}}]})
        return httpx.Response(200, json={"message": {"content": "Answer"}})

    async def access_token(_):
        return "test-token"

    await router.http.aclose()
    router.http = httpx.AsyncClient(transport=httpx.MockTransport(handle))
    router.chatgpt = SimpleNamespace(access_token=access_token)
    if provider == "gemini":

        async def generate(**kwargs):
            contents = kwargs["contents"]
            assert [c.role for c in contents] == ["user", "model", "user"]
            assert all(p.inline_data is None for c in contents for p in c.parts)
            assert "Captured example" in contents[-1].parts[0].text
            return SimpleNamespace(candidates=[], text="Answer")

        monkeypatch.setattr(router.genai.aio.models, "generate_content", generate)
    try:
        assert await router.once(payload, None) == "Answer"
    finally:
        await router.close()


def test_text_worker_followup_never_captures(monkeypatch):
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PyQt6.QtWidgets import QApplication

    import client

    app = QApplication.instance() or QApplication([])
    emitted = []

    def forbidden(*args):
        pytest.fail("Typed follow-up must not capture a screen")

    async def send(url, secret, path, body):
        payload = ScreenRequest.model_validate_json(body)
        assert payload.mode == "chat" and payload.image_base64 is None
        assert payload.screen_text == "OCR reference"
        assert len(payload.history) == 2
        body.clear()
        return (
            200,
            ScreenResponse(ok=True, text="Reply", request_id=payload.request_id).model_dump_json().encode(),
            1,
        )

    monkeypatch.setattr(client, "capture_request", forbidden)
    monkeypatch.setattr(client, "send_signed", send)
    worker = client.CaptureWorker(
        1,
        None,
        "https://test",
        b"x" * 32,
        "Follow-up",
        "chat",
        "OCR reference",
        [ChatTurn(role="user", content="First"), ChatTurn(role="assistant", content="Answer")],
    )
    worker.signals.result.connect(lambda generation, result: emitted.append(result))
    worker.run()
    app.processEvents()
    assert emitted[0][0].ok and emitted[0][1] == "OCR reference"
    assert worker.screen_text == "" and worker.history == []


def test_native_ocr_synthetic_image():
    pytest.importorskip("Vision")
    from PIL import Image, ImageDraw, ImageFont

    from client import extract_screen_text

    with Image.new("RGB", (1000, 160), "white") as image:
        draw = ImageDraw.Draw(image)
        font = ImageFont.truetype("/System/Library/Fonts/Helvetica.ttc", 48)
        draw.text((30, 40), "LOCAL OCR TEST 12345", font=font, fill="black")
        result = extract_screen_text(image.tobytes("raw", "BGRX"), image.size)
    assert "LOCAL OCR TEST 12345" in result


def test_controller_capture_choice_chat_and_escape(monkeypatch):
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PyQt6.QtCore import QObject, Qt, pyqtSignal
    from PyQt6.QtTest import QTest
    from PyQt6.QtWidgets import QApplication

    import client

    class Keys(QObject):
        trigger = pyqtSignal()
        dismiss = pyqtSignal()

        def __init__(self, *args):
            super().__init__()
            self.listener = SimpleNamespace(start=lambda: None, stop=lambda: None, is_alive=lambda: True)

    monkeypatch.setattr(client, "HotkeyBridge", Keys)
    import Quartz

    monkeypatch.setattr(Quartz, "CGPreflightScreenCaptureAccess", lambda: True)
    app = QApplication.instance() or QApplication([])
    controller = client.Controller(app, "https://test", b"x" * 32, "Describe", "cmd+f8")
    started = []
    monkeypatch.setattr(controller.pool, "start", lambda worker: started.append(worker))
    controller.keys.trigger.emit()
    assert controller.hud.isVisible() and not started
    assert controller.hud.windowFlags() & Qt.WindowType.WindowDoesNotAcceptFocus
    controller.hud.typing.click()
    controller.hud.input.setText("Typed message")
    QTest.keyClick(controller.hud.input, Qt.Key.Key_Return)
    assert len(started) == 1 and started[0].geometry is None
    controller.completed(controller.generation, (ScreenResponse(ok=True, text="Answer"), ""))
    controller.hud.capture_text.click()
    QTest.qWait(200)
    assert len(started) == 2 and started[1].mode == "text" and started[1].geometry is not None
    assert controller.hud.isVisible() and controller.busy
    controller.completed(controller.generation, (ScreenResponse(ok=True, text="Read text"), "OCR"))
    controller.hud.input.setText("Draft")
    assert controller.hud.isVisible()
    controller.hud.hide_button.click()
    assert not controller.hud.isVisible()
    controller.open_chat()
    assert controller.hud.windowFlags() & Qt.WindowType.WindowDoesNotAcceptFocus
    assert not controller.hud.input.isEnabled()
    assert controller.screen_text == "OCR" and controller.hud.input.text() == "Draft"
    controller.new_chat()
    assert controller.history == [] and controller.screen_text == ""
    controller.hud.capture_image.click()
    assert controller.hud.isVisible() and controller.busy
    assert len(started) == 3
    controller.dismiss()
    assert not controller.hud.isVisible()
    controller.completed(controller.generation, (ScreenResponse(ok=True, text="Hidden reply"), ""))
    assert not controller.hud.isVisible() and not controller.busy
    controller.open_chat()
    assert "Hidden reply" in controller.hud.text.toPlainText()
    assert not hasattr(controller, "timer")
    monkeypatch.setattr(Quartz, "CGPreflightScreenCaptureAccess", lambda: False)
    count = len(started)
    controller.capture("image")
    assert len(started) == count and not controller.busy
    assert "Screen Recording" in controller.hud.status.text()
    controller.listener_watch.stop()
    controller.hud.close()
    unavailable = client.Controller(
        app, "https://test", b"x" * 32, "Describe", "cmd+f8", hotkeys_enabled=False
    )
    assert not unavailable.listener_watch.isActive()
    unavailable.open_chat()
    assert unavailable.hud.isVisible()
    assert "Shortcut access" in unavailable.hud.status.text()
    unavailable.hud.close()


def test_text_capture_has_no_image_payload(monkeypatch):
    import client
    import native_capture

    def forbid_encode(*args):
        pytest.fail("Text capture must not encode a JPEG for upload")

    monkeypatch.setattr(native_capture, "capture_pixels", lambda geometry: (bytes(100 * 50 * 4), (100, 50)))
    monkeypatch.setattr(client, "extract_screen_text", lambda raw, size: "Screen reference")
    monkeypatch.setattr(client, "encode_capture", forbid_encode)
    payload = client.capture_request((0, 0, 100, 50), "Explain", "text")
    assert payload.mode == "chat" and payload.screen_text == "Screen reference"
    assert payload.image_base64 is payload.width is payload.height is None
