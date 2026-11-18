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
