"""A public AppKit NSPanel host for the Qt HUD on macOS.

Nonactivating behavior is selected at construction, not added to Qt's existing
window after construction. Qt still owns the widgets and handles their signals.
"""

from __future__ import annotations

import ctypes

import AppKit
import objc
from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import QWidget


class ScreenAgentPanel(AppKit.NSPanel):
    def canBecomeKeyWindow(self):
        return bool(getattr(self, "typing_enabled", False))

    def canBecomeMainWindow(self):
        return False


class NativePanelHost:
    def __init__(self, widget: QWidget):
        self.widget = widget
        self.panel = None
        self.container = QWidget(
            None,
            Qt.WindowType.Tool | Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowDoesNotAcceptFocus,
        )
        # Keep Qt's parent/visibility bookkeeping, without showing a second window.
        self.container.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
        self.container.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.container.resize(widget.size())
        original_flags = widget.windowFlags()
        try:
            widget.setParent(self.container, Qt.WindowType.Widget)
            widget.move(0, 0)
            self.container.show()
            self.view = objc.objc_object(c_void_p=ctypes.c_void_p(int(widget.winId())))
            self.panel = ScreenAgentPanel.alloc().initWithContentRect_styleMask_backing_defer_(
                AppKit.NSMakeRect(0, 0, widget.width(), widget.height()),
                AppKit.NSWindowStyleMaskNonactivatingPanel | AppKit.NSWindowStyleMaskBorderless,
                AppKit.NSBackingStoreBuffered,
                False,
            )
            if self.panel is None:
                raise RuntimeError("Could not create the native HUD panel")
