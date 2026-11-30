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
