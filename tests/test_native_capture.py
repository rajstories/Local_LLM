import io
import os
import sys
from types import SimpleNamespace

import pytest
from PIL import Image

from native_capture import capture_pixels, native_result


def test_native_callback_timeout_discards_late_result():
    callbacks = []
    with pytest.raises(TimeoutError):
        native_result(callbacks.append, timeout=0.001)
    callbacks[0](object(), None)
    assert native_result(lambda done: done("ready", None)) == "ready"
    with pytest.raises(ValueError):
        native_result(lambda done: done(None, "error"))


@pytest.mark.parametrize("wrong_display,missing_self", [(False, False), (True, False), (False, True)])
def test_capture_excludes_only_self_preserves_pixels_and_rejects_layout_drift(
    monkeypatch, wrong_display, missing_self
):
    Quartz = pytest.importorskip("Quartz")
    from Foundation import NSData

    with Image.new("RGB", (20, 10), (255, 0, 0)) as image, io.BytesIO() as output:
        image.save(output, format="PNG")
        data = NSData.dataWithBytes_length_(output.getvalue(), output.tell())
    source = Quartz.CGImageSourceCreateWithData(data, None)
    cgimage = Quartz.CGImageSourceCreateImageAtIndex(source, 0, None)
    own = SimpleNamespace(processID=lambda: os.getpid())
    other = SimpleNamespace(processID=lambda: os.getpid() + 1)
    display = SimpleNamespace(
        frame=lambda: SimpleNamespace(
            origin=SimpleNamespace(x=100 if wrong_display else -10, y=0),
            size=SimpleNamespace(width=10, height=5),
        )
    )
    content = SimpleNamespace(
        displays=lambda: [display], applications=lambda: [other] if missing_self else [own, other]
    )
    settings = {}
    filter_calls = []

    class Filter:
        @classmethod
        def alloc(cls):
            return cls()

        def initWithDisplay_excludingApplications_exceptingWindows_(self, chosen, apps, windows):
            assert chosen is display and apps == [own] and windows == []
