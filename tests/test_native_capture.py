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
            filter_calls.append(True)
            return self

        def pointPixelScale(self):
            return 2.0

    class Config:
        @classmethod
        def alloc(cls):
            return cls()

        def init(self):
            return self

        def setWidth_(self, width):
            settings["width"] = width

        def setHeight_(self, height):
            settings["height"] = height

        def setShowsCursor_(self, enabled):
            settings["cursor"] = enabled

        def setCapturesAudio_(self, enabled):
            settings["audio"] = enabled

    monkeypatch.setitem(
        sys.modules,
        "ScreenCaptureKit",
        SimpleNamespace(
            SCShareableContent=SimpleNamespace(
                getShareableContentExcludingDesktopWindows_onScreenWindowsOnly_completionHandler_=lambda desktop, onscreen, done: (
                    done(content, None)
                )
            ),
            SCContentFilter=Filter,
            SCStreamConfiguration=Config,
            SCScreenshotManager=SimpleNamespace(
                captureImageWithFilter_configuration_completionHandler_=lambda content_filter, config, done: (
                    done(cgimage, None)
                )
            ),
        ),
    )
    if wrong_display or missing_self:
        with pytest.raises(ValueError):
            capture_pixels((-10, 0, 10, 5))
        assert not filter_calls
    else:
        raw, size = capture_pixels((-10, 0, 10, 5))
        assert filter_calls == [True]
        assert settings == {"width": 20, "height": 10, "cursor": False, "audio": False}
        assert size == (20, 10)
        with Image.frombytes("RGB", size, raw, "raw", "BGRX") as result:
            assert result.getpixel((0, 0)) == (255, 0, 0)
