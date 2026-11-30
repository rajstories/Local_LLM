import base64
import io
import os
import random
import sys
from types import SimpleNamespace

import pytest
from PIL import Image

pytest.importorskip("PyQt6")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import QApplication

from client import HUD, HotkeyBridge, capture_payload, encode_capture, mac_permissions_granted


@pytest.mark.parametrize("size", [(3200, 1800), (900, 5000)])
def test_noisy_capture_size_limits_and_aspect_ratio(size):
    raw = random.Random(0).randbytes(size[0] * size[1] * 4)
    encoded, width, height = encode_capture(raw, size)
    jpeg = base64.b64decode(encoded)
    assert len(jpeg) <= 160 * 1024 and width <= 1600 and height <= 4096
    assert width * height <= 4_000_000
    assert abs(width / height - size[0] / size[1]) < 0.005
    with Image.open(io.BytesIO(jpeg)) as image:
        assert image.size == (width, height)


def test_mixed_dpi_uses_capture_dimensions_and_current_monitor(monkeypatch):
    import native_capture

    def pixels(geometry):
        if geometry != (-100, 0, 100, 50):
            raise ValueError("Display layout changed; retry the capture")
        return bytes(200 * 100 * 4), (200, 100)

    monkeypatch.setattr(native_capture, "capture_pixels", pixels)
    from bridge import ScreenRequest

    body, _ = capture_payload((-100, 0, 100, 50), "Describe")
    request = ScreenRequest.model_validate_json(body)
    assert (request.width, request.height) == (200, 100)
    with pytest.raises(ValueError, match="layout changed"):
        capture_payload((0, 0, 100, 50), "Describe")


def test_hud_does_not_request_focus():
    app = QApplication.instance() or QApplication([])
    hud = HUD()
    assert hud.testAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
    assert hud.testAttribute(Qt.WidgetAttribute.WA_MacAlwaysShowToolWindow)
    assert hud.windowFlags() & Qt.WindowType.WindowDoesNotAcceptFocus
    assert hud.input.focusPolicy() == Qt.FocusPolicy.NoFocus
    assert not hud.input.isEnabled() and not hud.send.isEnabled()
    assert hud.focusPolicy() == Qt.FocusPolicy.NoFocus
    assert hud.text.focusPolicy() == Qt.FocusPolicy.NoFocus
    hud.close()
    app.processEvents()


def test_typing_is_explicit_and_replies_do_not_change_focus_mode(monkeypatch):
    app = QApplication.instance() or QApplication([])
    hud = HUD()
    activations = []
    monkeypatch.setattr(hud, "activateWindow", lambda: activations.append(True))
    hud.present("Ready", app.primaryScreen())
    hud.set_busy(True)
    hud.present("Working", app.primaryScreen())
    assert not activations and hud.windowFlags() & Qt.WindowType.WindowDoesNotAcceptFocus
    hud.typing.click()
    assert activations == [True] and hud.isVisible()
    assert not hud.windowFlags() & Qt.WindowType.WindowDoesNotAcceptFocus
    assert hud.input.isEnabled() and not hud.send.isEnabled()
    hud.input.setText("Draft")
    hud.set_busy(False)
    hud.present("Reply", app.primaryScreen())
    assert activations == [True] and hud.input.text() == "Draft" and hud.send.isEnabled()
    hud.typing.click()
    assert hud.isVisible() and hud.windowFlags() & Qt.WindowType.WindowDoesNotAcceptFocus
    assert hud.input.text() == "Draft" and not hud.input.isEnabled()
    assert activations == [True]
    hud.close()


def test_native_host_dismissal_and_typing_do_not_recreate_qt_window(monkeypatch):
    app = QApplication.instance() or QApplication([])
    hud = HUD()
    events = []

    class Host:
        def present(self, x, y, width, height):
            events.append("present")
            hud.resize(width, height)
            hud.show()

        def hide(self):
            events.append("hide")

        def set_typing_enabled(self, enabled):
            events.append(("typing", enabled))

        def request_keyboard_focus(self):
            events.append("focus")

    def forbidden(*args):
        pytest.fail("Native-host mode must not activate or recreate Qt's top-level window")

    hud.native_panel = Host()
    monkeypatch.setattr(hud, "activateWindow", forbidden)
    monkeypatch.setattr(hud, "setWindowFlag", forbidden)
    hud.present("Reply", app.primaryScreen())
    hud.set_typing_enabled(True)
    hud.input.setText("Draft")
    hud.hide()
    hud.set_typing_enabled(False)
    assert not hud.isVisible() and hud.input.text() == "Draft"
    assert events == ["present", ("typing", True), "focus", "hide", ("typing", False)]
    hud.present("Reopened", app.primaryScreen())
    assert not hud.input.isEnabled()
    hud.close()
    assert events[-2:] == ["present", "hide"]


def test_hotkey_suppression_repeat_and_escape_scope(monkeypatch):
    events = []
    quartz = SimpleNamespace(
        kCGEventKeyDown=10,
        kCGEventKeyUp=11,
        kCGKeyboardEventKeycode=9,
        CGEventGetIntegerValueField=lambda event, field: event.code,
        CGEventGetFlags=lambda event: event.flags,
    )
    monkeypatch.setitem(sys.modules, "Quartz", quartz)
    fake = SimpleNamespace(
        code=100,
        flags=0,
        modifier_mask=15,
        held=set(),
        visible=SimpleNamespace(is_set=lambda: False),
        trigger=SimpleNamespace(emit=lambda: events.append("trigger")),
        dismiss=SimpleNamespace(emit=lambda: events.append("dismiss")),
    )
    f8, esc, other = [SimpleNamespace(code=code, flags=0) for code in (100, 53, 4)]
    assert HotkeyBridge.intercept(fake, 10, f8) is None
    assert HotkeyBridge.intercept(fake, 10, f8) is None
    assert events == ["trigger"]
    assert HotkeyBridge.intercept(fake, 11, f8) is None
    assert HotkeyBridge.intercept(fake, 10, esc) is esc
    assert HotkeyBridge.intercept(fake, 10, other) is other
    fake.visible.is_set = lambda: True
    assert HotkeyBridge.intercept(fake, 10, esc) is None
    fake.visible.is_set = lambda: False
    assert HotkeyBridge.intercept(fake, 11, esc) is None
    assert events == ["trigger", "dismiss"]


@pytest.mark.parametrize("screen,trusted", [(True, True), (True, False), (False, True)])
def test_permissions_use_application_services(monkeypatch, screen, trusted):
    monkeypatch.setitem(sys.modules, "Quartz", SimpleNamespace(CGPreflightScreenCaptureAccess=lambda: screen))
    monkeypatch.setitem(
        sys.modules, "ApplicationServices", SimpleNamespace(AXIsProcessTrusted=lambda: trusted)
    )
    assert mac_permissions_granted() is (screen and trusted)


def test_command_f8_media_key_does_not_open_music(monkeypatch):
    events = []
    monkeypatch.setitem(
        sys.modules,
        "Quartz",
        SimpleNamespace(
            kCGEventKeyDown=10,
            kCGEventKeyUp=11,
            kCGKeyboardEventKeycode=9,
            CGEventGetIntegerValueField=lambda event, field: event.code,
            CGEventGetFlags=lambda event: event.flags,
        ),
    )
    monkeypatch.setitem(
        sys.modules,
        "AppKit",
        SimpleNamespace(
            NSSystemDefined=14,
            NSEvent=SimpleNamespace(eventWithCGEvent_=lambda event: event),
        ),
    )
    fake = SimpleNamespace(
        code=100,
        flags=8,
        modifier_mask=15,
        held=set(),
        visible=SimpleNamespace(is_set=lambda: False),
        trigger=SimpleNamespace(emit=lambda: events.append("trigger")),
        dismiss=SimpleNamespace(emit=lambda: events.append("dismiss")),
    )

    def media(flags, state, key=16):
        return SimpleNamespace(flags=flags, subtype=lambda: 8, data1=lambda: (key << 16) | (state << 8))

    plain = media(0, 0x0A)
    assert HotkeyBridge.intercept(fake, 14, plain) is plain
    volume = media(8, 0x0A, 0)
    assert HotkeyBridge.intercept(fake, 14, volume) is volume
    assert HotkeyBridge.intercept(fake, 14, media(8, 0x0A)) is None
    assert HotkeyBridge.intercept(fake, 14, media(8, 0x0A)) is None
    assert events == ["trigger"]
    # Releasing Command first must still consume the matching F8 key-up.
    assert HotkeyBridge.intercept(fake, 14, media(0, 0x0B)) is None
    normal = SimpleNamespace(code=100, flags=8)
    assert HotkeyBridge.intercept(fake, 10, normal) is None
    assert events == ["trigger", "trigger"]


@pytest.mark.parametrize(
    "behavior,expected", [("accepted", True), ("ignored", False), ("raises", False), ("missing", False)]
)
def test_capture_exclusion_native_hint_fails_open(monkeypatch, behavior, expected):
    import client

    calls = []

    class Window:
        def setSharingType_(self, value):
            calls.append(value)
            if behavior == "raises":
                raise RuntimeError("unsupported native setting")

        def sharingType(self):
            return 0 if behavior == "accepted" else 1

    monkeypatch.setattr(client.sys, "platform", "darwin")
    monkeypatch.setattr(client.QApplication, "platformName", lambda: "cocoa")
    monkeypatch.delenv("AGENT_CAPTURE_EXCLUSION", raising=False)
    monkeypatch.setitem(sys.modules, "AppKit", SimpleNamespace(NSWindowSharingNone=0))

    def proxy(*, c_void_p):
        assert c_void_p.value == 1234
        return SimpleNamespace(window=lambda: None if behavior == "missing" else Window())

    monkeypatch.setitem(sys.modules, "objc", SimpleNamespace(objc_object=proxy))
    assert client.request_window_capture_exclusion(SimpleNamespace(winId=lambda: 1234)) is expected
    assert calls == ([] if behavior == "missing" else [0])
    monkeypatch.setenv("AGENT_CAPTURE_EXCLUSION", "0")
    calls.clear()
    assert client.request_window_capture_exclusion(SimpleNamespace(winId=lambda: 1234)) is False
    assert not calls


def test_hud_reopens_and_accepts_chat_when_native_hint_unavailable(monkeypatch):
    import client

    calls = []
    monkeypatch.setattr(
        client, "request_window_capture_exclusion", lambda widget: calls.append(widget) or False
    )
    app = QApplication.instance() or QApplication([])
    hud = HUD()
    submitted = []
    hud.submitted.connect(lambda: submitted.append(hud.input.text()))
    for _ in range(2):
        hud.present("Existing reply", app.primaryScreen())
        app.processEvents()
        assert hud.isVisible() and hud.text.toPlainText() == "Existing reply"
        hud.input.setText("Follow-up")
        hud.input.returnPressed.emit()
        hud.hide()
    assert calls == [hud, hud] and submitted == ["Follow-up", "Follow-up"]
    hud.close()
