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
assert host.panel.isKeyWindow() and hud.input.isEnabled()
hud.input.setText('Retained draft')
hud.set_busy(True)
assert not hud.send.isEnabled()
hud.hide()
hud.set_typing_enabled(False)
app.processEvents()
assert not hud.isVisible() and not host.panel.isVisible()
assert not host.panel.canBecomeKeyWindow()
hud.set_busy(False)
for _ in range(3):
    hud.present('Next synthetic reply', app.primaryScreen())
    app.processEvents()
    assert hud.text.toPlainText() == 'Next synthetic reply'
    assert hud.input.text() == 'Retained draft'
    assert host.view.window() == host.panel and not host.view.isHidden()
    assert not hud.input.isEnabled() and not host.panel.isKeyWindow()
    hud.hide()
    app.processEvents()
    assert not host.panel.isVisible()
hud.present('Closing', app.primaryScreen())
hud.close()
app.processEvents()
assert not host.panel.isVisible()
"""
    env = dict(os.environ, QT_QPA_PLATFORM="cocoa", QT_MAC_DISABLE_FOREGROUND_APPLICATION_TRANSFORM="1")
    result = subprocess.run(
        [sys.executable, "-c", script],
        cwd=Path(__file__).resolve().parents[1],
        env=env,
        capture_output=True,
        text=True,
        timeout=25,
    )
    assert result.returncode == 0, result.stdout + result.stderr
