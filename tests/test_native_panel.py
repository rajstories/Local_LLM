"""Exercise the real Cocoa host in a separate process from offscreen Qt tests."""

import os
import subprocess
import sys
from pathlib import Path

import pytest


@pytest.mark.skipif(sys.platform != "darwin", reason="Requires native AppKit")
def test_native_panel_visibility_typing_and_reopening():
    pytest.importorskip("AppKit")
    script = """
import AppKit
from PyQt6.QtWidgets import QApplication
from client import HUD

AppKit.NSApplication.sharedApplication().setActivationPolicy_(
    AppKit.NSApplicationActivationPolicyAccessory)
app = QApplication([])
app.setQuitOnLastWindowClosed(False)
hud = HUD()
host = hud.native_panel
assert host is not None
assert not hud.isVisible() and not host.panel.isVisible()
assert not host.panel.canBecomeKeyWindow()
assert host.panel.styleMask() & AppKit.NSWindowStyleMaskNonactivatingPanel
hud.present('Synthetic reply', app.primaryScreen())
app.processEvents()
assert hud.isVisible() and host.panel.isVisible()
assert host.view.window() == host.panel and not host.view.isHidden()
assert not host.panel.isKeyWindow()
hud.set_typing_enabled(True)
app.processEvents()
