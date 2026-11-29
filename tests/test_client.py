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
