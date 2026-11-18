"""Single-frame macOS capture excluding this process's windows (macOS 14+)."""

from __future__ import annotations

import io
import os
import threading

from PIL import Image


def native_result(start, timeout: float = 5.0):
    """Bridge an asynchronous native callback without blocking the Qt main thread."""
    ready, lock = threading.Event(), threading.Lock()
    state = {"active": True}
    result = []

    def completed(value, error):
        with lock:
            if not state["active"]:
                return
            result.extend((value, error))
            ready.set()

    start(completed)
    signalled = ready.wait(timeout)
    with lock:
        state["active"] = False
        if not signalled:
            result.clear()
            raise TimeoutError("Native screen capture timed out")
        value, error = result
        result.clear()
    if error is not None or value is None:
        raise ValueError("Native screen capture failed; check Screen Recording permission")
    return value


def capture_pixels(geometry: tuple[int, int, int, int]) -> tuple[bytes, tuple[int, int]]:
    import objc
    import Quartz
    import ScreenCaptureKit as SC
    from Foundation import NSMutableData

    with objc.autorelease_pool():
        content = native_result(
            lambda done: (
                SC.SCShareableContent.getShareableContentExcludingDesktopWindows_onScreenWindowsOnly_completionHandler_(
                    False, True, done
                )
            )
        )
        x, y, width, height = geometry
        matches = []
        for display in content.displays():
            frame = display.frame()
            if all(
                abs(a - b) <= 2
                for a, b in zip(
                    (frame.origin.x, frame.origin.y, frame.size.width, frame.size.height),
                    geometry,
                    strict=True,
                )
            ):
                matches.append(display)
        if len(matches) != 1:
            raise ValueError("Display layout changed; retry the capture")
        display = matches[0]
        own_apps = [app for app in content.applications() if app.processID() == os.getpid()]
        if not own_apps:
            # Never silently include the assistant if exclusion cannot be established.
            raise ValueError("Could not identify the assistant window for capture exclusion")
        content_filter = SC.SCContentFilter.alloc().initWithDisplay_excludingApplications_exceptingWindows_(
            display, own_apps, []
        )
        config = SC.SCStreamConfiguration.alloc().init()
        # Use the display's reported point-to-pixel scale, including rotated displays.
        scale = float(content_filter.pointPixelScale())
        pixel_width, pixel_height = max(1, round(width * scale)), max(1, round(height * scale))
        reduction = min(1.0, (16_000_000 / (pixel_width * pixel_height)) ** 0.5)
        config.setWidth_(max(1, round(pixel_width * reduction)))
        config.setHeight_(max(1, round(pixel_height * reduction)))
        config.setShowsCursor_(False)
        config.setCapturesAudio_(False)
        image = native_result(
            lambda done: SC.SCScreenshotManager.captureImageWithFilter_configuration_completionHandler_(
                content_filter, config, done
            )
        )
        # ImageIO normalizes native bitmap layouts; don't assume BGRA/RGBA byte order.
        data = NSMutableData.data()
        destination = Quartz.CGImageDestinationCreateWithData(data, "public.png", 1, None)
        if destination is None:
            raise ValueError("Could not prepare captured image")
        Quartz.CGImageDestinationAddImage(destination, image, None)
        if not Quartz.CGImageDestinationFinalize(destination):
            raise ValueError("Could not convert captured image")
        with io.BytesIO(bytes(data)) as buffer, Image.open(buffer) as source, source.convert("RGB") as rgb:
            raw, size = rgb.tobytes("raw", "BGRX"), rgb.size
        del image, destination, data, content
    return raw, size
