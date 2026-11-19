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
            self.panel.typing_enabled = False
            self.panel.setReleasedWhenClosed_(False)
            self.panel.setTitle_("Xe labs Startup")
            self.panel.setContentView_(self.view)
            self.panel.setLevel_(AppKit.NSFloatingWindowLevel)
            self.panel.setHidesOnDeactivate_(False)
            self.panel.setBecomesKeyOnlyIfNeeded_(True)
            self.panel.setOpaque_(False)
            self.panel.setBackgroundColor_(AppKit.NSColor.clearColor())
            self.panel.setAnimationBehavior_(AppKit.NSWindowAnimationBehaviorNone)
            self.panel.setCollectionBehavior_(
                AppKit.NSWindowCollectionBehaviorFullScreenAuxiliary
                | AppKit.NSWindowCollectionBehaviorMoveToActiveSpace
            )
            widget.hide()
        except Exception:
            if self.panel is not None:
                self.panel.orderOut_(None)
                self.panel.setContentView_(None)
            widget.setParent(None, original_flags)
            self.container.close()
            raise

    def present(self, x: int, y: int, width: int, height: int):
        self.container.resize(width, height)
        self.widget.setGeometry(0, 0, width, height)
        # Qt uses a top-left origin; AppKit uses the primary display's bottom-left.
        primary = AppKit.NSScreen.screens()[0].frame()
        primary_top = primary.origin.y + primary.size.height
        self.panel.setFrame_display_(AppKit.NSMakeRect(x, primary_top - y - height, width, height), False)
        self.widget.show()
        # QWidget.show() reparents its native view back into the Qt container.
        # Reattach it on every presentation, including reopening after Hide.
        if self.view.window() != self.panel:
            self.panel.setContentView_(None)
            self.panel.setContentView_(self.view)
        self.panel.orderFrontRegardless()

    def hide(self):
        self.panel.orderOut_(None)

    def set_typing_enabled(self, enabled: bool):
        self.panel.typing_enabled = enabled
        if not enabled and self.panel.isKeyWindow():
            self.panel.resignKeyWindow()

    def request_keyboard_focus(self):
        if self.panel.typing_enabled and self.panel.isVisible():
            self.panel.makeKeyWindow()
            self.panel.makeFirstResponder_(self.view)
