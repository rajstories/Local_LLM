"""Silent macOS screen assistant. Build the LSUIElement app with setup_mac.sh."""

from __future__ import annotations

import asyncio
import base64
import fcntl
import io
import logging
import os
import sys
import threading
from pathlib import Path

import httpx
from dotenv import load_dotenv
from PIL import Image
from PyQt6.QtCore import QEvent, QObject, QRunnable, Qt, QThreadPool, QTimer, pyqtSignal
from PyQt6.QtGui import QCursor
from PyQt6.QtWidgets import (
    QApplication,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from bridge import ChatTurn, ErrorCode, ScreenRequest, ScreenResponse, secret_bytes, send_signed, validate_url

LOG = logging.getLogger("screen_agent.client")
CONFIG_DIR = Path.home() / "Library/Application Support/ScreenAgent"
FKEY_CODES = {
    "f1": 122,
    "f2": 120,
    "f3": 99,
    "f4": 118,
    "f5": 96,
    "f6": 97,
    "f7": 98,
    "f8": 100,
    "f9": 101,
    "f10": 109,
    "f11": 103,
    "f12": 111,
    "f13": 105,
    "f14": 107,
    "f15": 113,
    "f16": 106,
    "f17": 64,
    "f18": 79,
    "f19": 80,
    "f20": 90,
}


def encode_capture(raw: bytes | bytearray, size: tuple[int, int]) -> tuple[str, int, int]:
    """Use the actual captured pixel size, never multiply Qt geometry by a guessed DPR."""
    with Image.frombytes("RGB", size, raw, "raw", "BGRX") as original:
        original.thumbnail((1600, 4096), Image.Resampling.LANCZOS)
        if original.width * original.height > 4_000_000:
            scale = (4_000_000 / (original.width * original.height)) ** 0.5
            original.thumbnail(
                (int(original.width * scale), int(original.height * scale)), Image.Resampling.LANCZOS
            )
        # Keep Q72; reduce dimensions further for high-entropy screens.
        while True:
            with io.BytesIO() as output:
                original.save(output, format="JPEG", quality=72, optimize=True)
                if output.tell() <= 160 * 1024:
                    return (
                        base64.b64encode(output.getvalue()).decode("ascii"),
                        original.width,
                        original.height,
                    )
            original.thumbnail(
                (max(1, int(original.width * 0.8)), max(1, int(original.height * 0.8))),
                Image.Resampling.LANCZOS,
            )


def extract_screen_text(raw: bytes | bytearray, size: tuple[int, int]) -> str:
    """Apple Vision OCR stays on this Mac; its image is released before any upload."""
    import objc
    import Vision
    from Foundation import NSData, NSDictionary

    with objc.autorelease_pool():
        with Image.frombytes("RGB", size, raw, "raw", "BGRX") as image, io.BytesIO() as output:
            image.save(output, format="PNG")
            data = NSData.dataWithBytes_length_(output.getvalue(), output.tell())
        request = Vision.VNRecognizeTextRequest.alloc().init()
        request.setRecognitionLevel_(Vision.VNRequestTextRecognitionLevelFast)
        request.setUsesLanguageCorrection_(False)  # Preserve code identifiers.
        handler = Vision.VNImageRequestHandler.alloc().initWithData_options_(data, NSDictionary.dictionary())
        deadline = threading.Timer(12, request.cancel)
        deadline.daemon = True
        deadline.start()
        try:
            success, error = handler.performRequests_error_([request], None)
            if not success or error is not None:
                raise ValueError("Local text recognition failed; try Image capture")
            lines = []
            for observation in request.results() or []:
                candidates = observation.topCandidates_(1)
                if candidates:
                    lines.append(str(candidates[0].string()))
            text = "\n".join(lines).strip()
        finally:
            deadline.cancel()
            del handler, request, data
    if not text:
        raise ValueError("No screen text found. Try Image capture or type a question.")
    return text if len(text) <= 12000 else text[:11960] + "\n[Remaining screen text omitted]"


def capture_request(geometry: tuple[int, int, int, int], prompt: str, mode: str = "image") -> ScreenRequest:
    from native_capture import capture_pixels

    raw, size = capture_pixels(geometry)
    try:
        if mode == "text":
            text = extract_screen_text(raw, size)
            return ScreenRequest(mode="chat", screen_text=text, prompt=prompt)
        encoded, pixel_width, pixel_height = encode_capture(raw, size)
        return ScreenRequest(image_base64=encoded, width=pixel_width, height=pixel_height, prompt=prompt)
    finally:
        del raw


def capture_payload(geometry: tuple[int, int, int, int], prompt: str) -> tuple[bytearray, str]:
    request = capture_request(geometry, prompt)
    request_id = str(request.request_id)
    body = bytearray(request.model_dump_json().encode("utf-8"))
    del request
    return body, request_id


class WorkerSignals(QObject):
    result = pyqtSignal(int, object)


class CaptureWorker(QRunnable):
    def __init__(
        self,
        generation: int,
        geometry: tuple[int, int, int, int] | None,
        url: str,
        secret: bytes,
        prompt: str,
        mode: str = "image",
        screen_text: str = "",
        history: list[ChatTurn] | None = None,
    ):
        super().__init__()
        self.generation, self.geometry, self.url, self.secret, self.prompt = (
            generation,
            geometry,
            url,
            secret,
            prompt,
        )
        self.mode, self.screen_text, self.history = mode, screen_text, list(history or [])
        self.signals = WorkerSignals()

    def run(self):
        body = None
        try:
            request = (
                capture_request(self.geometry, self.prompt, self.mode)
                if self.geometry is not None
                else ScreenRequest(
                    mode="chat", prompt=self.prompt, screen_text=self.screen_text, history=self.history
                )
            )
            self.screen_text = request.screen_text
            request_id = str(request.request_id)
            body = bytearray(request.model_dump_json(exclude_none=True).encode("utf-8"))
            del request
            status, data, elapsed = asyncio.run(send_signed(self.url, self.secret, "/v1/screen", body))
            try:
                response = ScreenResponse.model_validate_json(data)
            except ValueError:
                response = ScreenResponse(
                    ok=False,
                    error=ErrorCode.NETWORK_ERROR,
                    message=f"Bridge returned HTTP {status}; check TLS proxy and service health.",
                )
            if response.request_id is not None and str(response.request_id) != request_id:
                raise ValueError("Response request ID mismatch")
            if response.ok and status != 200:
                raise ValueError("Response status mismatch")
            response.elapsed_ms = elapsed
        except (TimeoutError, httpx.TimeoutException):
            response = ScreenResponse(
                ok=False,
                error=ErrorCode.UPSTREAM_TIMEOUT,
                message="Request timed out. Retry your question or choose a new capture.",
                retryable=True,
            )
        except httpx.TransportError:
            response = ScreenResponse(
                ok=False,
                error=ErrorCode.NETWORK_ERROR,
                message="Connection failed. Check the network and server certificate.",
                retryable=True,
            )
        except ValueError:
            response = ScreenResponse(
                ok=False,
                error=ErrorCode.INVALID_REQUEST,
                message="Could not read screen text or validate the reply. Try Image capture or type a question.",
            )
        except Exception as exc:
            LOG.error("Capture worker failed: %s", type(exc).__name__)
            response = ScreenResponse(
                ok=False,
                error=ErrorCode.INTERNAL_ERROR,
                message="Capture failed. Check Screen Recording permission and monitor layout.",
            )
        finally:
            if body is not None:
                body.clear()
        self.history.clear()
        self.signals.result.emit(self.generation, (response, self.screen_text))
        self.screen_text = ""


def request_window_capture_exclusion(widget: QWidget) -> bool:
    """Request the legacy flag on this window only; never treat it as a capture guarantee."""
    if (
        sys.platform != "darwin"
        or QApplication.platformName() != "cocoa"
        or os.getenv("AGENT_CAPTURE_EXCLUSION", "1") == "0"
    ):
        return False
    try:
        import ctypes

        import AppKit
        import objc

        # On Cocoa, Qt's WId is an NSView*, not an NSWindow*.
        view = objc.objc_object(c_void_p=ctypes.c_void_p(int(widget.winId())))
        window = view.window()
        if window is None:
            return False
        window.setSharingType_(AppKit.NSWindowSharingNone)
        return window.sharingType() == AppKit.NSWindowSharingNone
    except Exception as exc:
        # Optional compatibility hint: unsupported native APIs must not stop the HUD.
        LOG.debug("Window capture-exclusion request unavailable: %s", type(exc).__name__)
        return False


class HUD(QWidget):
    interacted = pyqtSignal()
    capture_selected = pyqtSignal(str)
    submitted = pyqtSignal()
    reset_requested = pyqtSignal()

    def __init__(self):
        super().__init__(
            None,
            Qt.WindowType.Tool
            | Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.WindowDoesNotAcceptFocus,
        )
        self.native_panel = None
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setAttribute(Qt.WidgetAttribute.WA_MacAlwaysShowToolWindow)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setWindowTitle("Xe labs Startup")
        self.resize(500, 440)
        layout = QVBoxLayout(self)
        self.title = QLabel("Xe labs Startup  ·  Esc to dismiss")
        self.text = QTextEdit()
        self.text.setReadOnly(True)
        self.text.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.text.setAcceptRichText(False)
        self.text.viewport().installEventFilter(self)
        self.text.viewport().setMouseTracking(True)
        self.status = QLabel("Choose a capture, or enable typing to chat.")
        self.status.setWordWrap(True)
        choices = QHBoxLayout()
        self.capture_text = QPushButton("Capture Text")
        self.capture_image = QPushButton("Capture Image")
        self.new_chat = QPushButton("New chat")
        for button in (self.capture_text, self.capture_image, self.new_chat):
            button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            choices.addWidget(button)
        self.capture_text.clicked.connect(lambda: self.capture_selected.emit("text"))
        self.capture_image.clicked.connect(lambda: self.capture_selected.emit("image"))
        self.new_chat.clicked.connect(self.reset_requested.emit)
        self.input = QLineEdit()
        self.input.setPlaceholderText("Type a question… Enter to send")
        self.input.setMaxLength(4000)
        self.input.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.input.setEnabled(False)
        self.input.installEventFilter(self)
        self.input.textChanged.connect(lambda _: self.interacted.emit())
        self.input.returnPressed.connect(self.submitted.emit)
        self.send = QPushButton("Send")
        self.send.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.send.clicked.connect(self.submitted.emit)
        self.send.setEnabled(False)
        self.typing_enabled = False
        self.busy = False
        self.typing = QPushButton("Enable typing (takes focus)")
        self.typing.setCheckable(True)
        self.typing.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.typing.toggled.connect(self.set_typing_enabled)
        self.hide_button = QPushButton("Hide")
        self.hide_button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.focus_note = QLabel("Typing switches focus away from your other app.")
        self.focus_note.setWordWrap(True)
        controls = QHBoxLayout()
        controls.addWidget(self.typing)
        controls.addWidget(self.hide_button)
        composer = QHBoxLayout()
        composer.addWidget(self.input)
        composer.addWidget(self.send)
        layout.addWidget(self.title)
        layout.addLayout(choices)
        layout.addWidget(self.status)
        layout.addWidget(self.text)
        layout.addWidget(self.focus_note)
        layout.addLayout(controls)
        layout.addLayout(composer)
        self.setStyleSheet(
            "QWidget { color: #f2f4f8; background: rgba(22, 26, 35, 225); border-radius: 12px; }"
            "QLabel { padding: 9px; font-weight: bold; }"
            "QTextEdit { padding: 10px; border: none; font-size: 14px; }"
            "QLineEdit { padding: 10px; background: #252d3b; border: 1px solid #536079; }"
            "QPushButton { padding: 9px; background: #35445f; }"
            "QPushButton:disabled { color: #8892a0; background: #202632; }"
        )
        if sys.platform == "darwin" and QApplication.platformName() == "cocoa":
            from native_panel import NativePanelHost

            self.native_panel = NativePanelHost(self)

    def eventFilter(self, watched, event):
        if event.type() in (
            QEvent.Type.Wheel,
            QEvent.Type.MouseMove,
            QEvent.Type.MouseButtonPress,
            QEvent.Type.KeyPress,
            QEvent.Type.FocusIn,
            QEvent.Type.FocusOut,
        ):
            self.interacted.emit()
        return super().eventFilter(watched, event)

    def showEvent(self, event):
        super().showEvent(event)
        # Reapply on reopening, without changing focus, mouse input, or window level.
        request_window_capture_exclusion(self)

    def present(self, text: str, screen):
        if screen is None:
            return
        area = screen.availableGeometry()
        width = min(500, max(160, area.width() - 32))
        height = min(440, max(100, area.height() - 32))
        x, y = area.right() - width - 16, area.bottom() - height - 16
        self.text.setPlainText(text)
        if self.native_panel is not None:
            self.native_panel.present(x, y, width, height)
            request_window_capture_exclusion(self)
        else:
            self.resize(width, height)
            self.move(x, y)
            self.show()
        scrollbar = self.text.verticalScrollBar()
        scrollbar.setValue(scrollbar.maximum())

    def hide(self):
        if self.native_panel is not None:
            self.native_panel.hide()
        super().hide()

    def closeEvent(self, event):
        if self.native_panel is not None:
            self.native_panel.hide()
        super().closeEvent(event)

    def set_busy(self, busy: bool):
        self.busy = busy
        for widget in (self.capture_text, self.capture_image, self.new_chat):
            widget.setEnabled(not busy)
        self.send.setEnabled(not busy and self.typing_enabled)

    def set_typing_enabled(self, enabled: bool):
        if enabled == self.typing_enabled:
            return
        self.typing_enabled = enabled
        self.typing.setChecked(enabled)
        visible = self.isVisible()
        geometry = self.geometry()
        if self.native_panel is not None:
            self.native_panel.set_typing_enabled(enabled)
        else:
            # Changing top-level flags hides the fallback widget; restore it below.
            self.setWindowFlag(Qt.WindowType.WindowDoesNotAcceptFocus, not enabled)
            self.setGeometry(geometry)
        self.input.setEnabled(enabled)
        self.input.setFocusPolicy(Qt.FocusPolicy.ClickFocus if enabled else Qt.FocusPolicy.NoFocus)
        self.send.setEnabled(enabled and not self.busy)
        self.typing.setText("Stop typing" if enabled else "Enable typing (takes focus)")
        if visible:
            if self.native_panel is None:
                self.show()
            if enabled:
                # This is the only explicit focus request, following the user's click.
                if self.native_panel is not None:
                    self.native_panel.request_keyboard_focus()
                else:
                    self.activateWindow()
                self.input.setFocus(Qt.FocusReason.OtherFocusReason)


class HotkeyBridge(QObject):
    trigger = pyqtSignal()
    dismiss = pyqtSignal()

    def __init__(self, hotkey: str, hud_visible: threading.Event):
        super().__init__()
        import Quartz

        from hotkey_listener import make_listener

        parts = [part.strip().lower().strip("<>") for part in hotkey.split("+")]
        key = parts[-1]
        modifiers = {
            "ctrl": Quartz.kCGEventFlagMaskControl,
            "alt": Quartz.kCGEventFlagMaskAlternate,
            "shift": Quartz.kCGEventFlagMaskShift,
            "cmd": Quartz.kCGEventFlagMaskCommand,
        }
        if key not in FKEY_CODES or any(part not in modifiers for part in parts[:-1]):
            raise ValueError("AGENT_HOTKEY must be F1..F20, optionally prefixed with ctrl+alt+shift+cmd")
        self.code, self.flags = FKEY_CODES[key], 0
        for part in parts[:-1]:
            self.flags |= modifiers[part]
        self.modifier_mask = sum(modifiers.values())
        self.visible, self.held = hud_visible, set()
        self.listener = make_listener(self.intercept, self.held.clear)

    def intercept(self, event_type, event):
        import Quartz

        if event_type in (Quartz.kCGEventKeyDown, Quartz.kCGEventKeyUp):
            code = Quartz.CGEventGetIntegerValueField(event, Quartz.kCGKeyboardEventKeycode)
            down = event_type == Quartz.kCGEventKeyDown
        else:
            import AppKit

            if event_type != AppKit.NSSystemDefined or self.code != FKEY_CODES["f8"]:
                return event
            media = AppKit.NSEvent.eventWithCGEvent_(event)
            # F8 can arrive as Play/Pause when the keyboard uses media keys.
            # Decode the same subtype/key/state layout used by pynput's Darwin backend.
            if media is None or media.subtype() != 8:
                return event
            data = media.data1()
            state = (data >> 8) & 0xFF
            if (data >> 16) & 0xFFFF != 16 or state not in (0x0A, 0x0B):
                return event
            code, down = self.code, state == 0x0A
        flags = Quartz.CGEventGetFlags(event) & self.modifier_mask
        matches = code == self.code and flags == self.flags
        escape = code == 53 and self.visible.is_set()
        if code in self.held or (down and (matches or escape)):
            if down and code not in self.held:
                self.held.add(code)
                if escape:
                    self.dismiss.emit()
                else:
                    LOG.info("Configured hotkey received")
                    self.trigger.emit()
            elif not down:
                self.held.discard(code)
            return None  # consume only our hotkey / active-HUD Escape, including repeats
        return event


class Controller(QObject):
    def __init__(
        self,
        app: QApplication,
        url: str,
        secret: bytes,
        prompt: str,
        hotkey: str,
        hotkeys_enabled: bool = True,
    ):
        super().__init__()
        self.app, self.url, self.secret, self.prompt = app, url, secret, prompt
        self.hud = HUD()
        self.visible = threading.Event()
        self.busy, self.generation, self.dismissed = False, 0, False
        self.pool = QThreadPool(self)
        self.pool.setMaxThreadCount(1)
        self.worker = None
        self.keys = HotkeyBridge(hotkey, self.visible)
        self.keys.trigger.connect(self.open_chat)
        self.keys.dismiss.connect(self.dismiss)
        self.hud.capture_selected.connect(self.capture)
        self.hud.submitted.connect(self.submit)
        self.hud.reset_requested.connect(self.new_chat)
        self.hud.hide_button.clicked.connect(self.dismiss)
        self.history: list[ChatTurn] = []
        self.screen_text = ""
        self.transcript = ""
        self.pending_prompt = ""
        self.capture_screen = None
        self.listener_watch = QTimer(self)
        self.listener_watch.setInterval(5000)
        self.listener_watch.timeout.connect(self.check_listener)
        if hotkeys_enabled:
            self.keys.listener.start()
            self.listener_watch.start()
        else:
            self.hud.status.setText(
                "Shortcut access is unavailable. Enable Accessibility for this app, then restart it. You can still type to chat."
            )
        app.aboutToQuit.connect(self.shutdown)

    def target_screen(self):
        return self.app.screenAt(QCursor.pos()) or self.app.primaryScreen()

    def show_text(self, text: str):
        self.hud.present(text, self.target_screen())
        self.visible.set()

    def open_chat(self):
        LOG.info("Opening assistant window")
        if not self.hud.isVisible():
            self.capture_screen = self.target_screen()
        self.dismissed = False
        self.show_text(self.transcript or "Choose Capture Text or Capture Image, or enable typing to chat.")

    def new_chat(self):
        if self.busy:
            return
        self.history.clear()
        self.screen_text = self.transcript = ""
        self.hud.input.clear()
        self.hud.status.setText("Choose a capture, or enable typing to chat.")
        self.open_chat()

    def capture(self, mode: str):
        if self.busy or mode not in {"text", "image"}:
            return
        import Quartz

        if not Quartz.CGPreflightScreenCaptureAccess():
            self.hud.status.setText(
                "Screen Recording access is unavailable. Enable it for this app and restart before capturing."
            )
            return
        screen = self.capture_screen
        if screen not in self.app.screens():
            screen = self.target_screen()
        if screen is None:
            return
        self.history.clear()
        self.screen_text = self.transcript = ""
        self.begin_request(self.hud.input.text().strip() or self.prompt)
        self.hud.status.setText("Reading screen text locally…" if mode == "text" else "Sending screenshot…")
        self.show_text("Reading screen text…" if mode == "text" else "Capturing image…")
        rect = screen.geometry()
        geometry = rect.x(), rect.y(), rect.width(), rect.height()
        generation = self.generation
        # Native capture excludes our windows; the HUD stays visible throughout.
        self.dispatch(geometry, mode, generation)

    def begin_request(self, prompt: str):
        self.busy, self.dismissed = True, False
        self.generation += 1
        self.pending_prompt = prompt
        self.hud.input.clear()
        self.hud.set_busy(True)
        self.visible.set()

    def submit(self):
        prompt = self.hud.input.text().strip()
        if self.busy or not prompt:
            return
        self.begin_request(prompt)
        self.hud.status.setText("Luna is replying… No new screenshot is sent.")
        self.dispatch(None, "chat", self.generation)

    def dispatch(self, geometry, mode, generation):
        if generation != self.generation:
            return
        if self.dismissed:
            self.busy = False
            self.hud.set_busy(False)
            return
        worker = CaptureWorker(
            generation,
            geometry,
            self.url,
            self.secret,
            self.pending_prompt,
            mode,
            self.screen_text,
            self.history,
        )
        worker.signals.result.connect(self.completed)
        self.worker = worker
        self.pool.start(worker)

    def completed(self, generation: int, result):
        response, screen_text = result
        mode = self.worker.mode if self.worker else "chat"
        self.busy = False
        self.worker = None
        self.hud.set_busy(False)
        if generation != self.generation:
            return
        self.screen_text = screen_text
        if response.ok:
            self.history.extend(
                [
                    ChatTurn(role="user", content=self.pending_prompt),
                    ChatTurn(role="assistant", content=response.text[:20000]),
                ]
            )
            # Preserve complete question/answer pairs within the wire context budget.
            while len(self.history) > 6 or sum(len(turn.content) for turn in self.history) > 24000:
                del self.history[:2]
            self.transcript = "\n\n".join(
                ("You: " if turn.role == "user" else "Luna: ") + turn.content for turn in self.history
            )
            if mode == "text":
                self.hud.status.setText("Text captured locally. Chat below; no image was uploaded.")
            elif mode == "image":
                self.hud.status.setText(
                    "Image analyzed. Follow-ups use this answer; capture again for more detail."
                )
            else:
                self.hud.status.setText("Reply ready. Follow-ups send text only.")
            if not self.dismissed:
                self.show_text(self.transcript)
        else:
            self.hud.status.setText(f"{response.error}: {response.message}")
            if not self.hud.input.text():
                self.hud.input.setText(self.pending_prompt)
            if not self.dismissed:
                self.show_text(self.transcript or "Try again, type a question, or choose another capture.")
        self.pending_prompt = ""

    def dismiss(self):
        self.dismissed = True
        if self.busy and self.worker is None:
            # Invalidate the queued capture even if the user immediately reopens.
            self.generation += 1
            self.busy = False
            self.hud.set_busy(False)
        self.hud.hide()
        self.hud.set_typing_enabled(False)
        self.visible.clear()
        # Keep only bounded text context in RAM so the hotkey can reopen this chat.

    def check_listener(self):
        if not self.keys.listener.is_alive():
            LOG.error("Hotkey listener stopped; verify Accessibility and Input Monitoring permissions")
            self.listener_watch.stop()
            self.hud.status.setText(
                "Keyboard shortcut unavailable. Check Accessibility permission, then restart the app. Use Open Assistant to access chat."
            )

    def shutdown(self):
        self.keys.listener.stop()
        self.pool.waitForDone(50000)


def mac_permissions_granted() -> bool:
    import ApplicationServices
    import Quartz

    screen = bool(Quartz.CGPreflightScreenCaptureAccess())
    accessibility = bool(ApplicationServices.AXIsProcessTrusted())
    LOG.info("Permissions: screen_recording=%s accessibility=%s", screen, accessibility)
    return screen and accessibility


def poll_open_request(path, open_window):
    try:
        path.unlink()
    except FileNotFoundError:
        return False
    except OSError:
        LOG.exception("Could not consume window-open request")
        return False
    open_window()
    return True


def main() -> int:
    if sys.platform != "darwin":
        raise SystemExit("This client requires macOS")
    import AppKit

    CONFIG_DIR.mkdir(parents=True, exist_ok=True, mode=0o700)
    log_path = CONFIG_DIR / "client.log"
    from logging.handlers import RotatingFileHandler

    handler = RotatingFileHandler(log_path, maxBytes=256 * 1024, backupCount=2)
    os.chmod(log_path, 0o600)
    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s", handlers=[handler]
    )
    # Prevent two login/app launches from registering competing hotkey taps.
    with (CONFIG_DIR / "client.lock").open("w") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            if "--show" in sys.argv:
                (CONFIG_DIR / "open-request").touch(mode=0o600)
            return 0
        try:
            load_dotenv(os.getenv("AGENT_ENV_FILE", str(CONFIG_DIR / ".env")), override=False)
            url = validate_url(os.environ["AGENT_URL"])
            secret = secret_bytes(os.environ["AGENT_SECRET"])
            import ApplicationServices

            if not mac_permissions_granted():
                LOG.error(
                    "Grant Screen Recording and Accessibility to Xe labs Startup.app in System Settings, then relaunch"
                )
            # Qt otherwise activates itself at launch, even for a passive first window.
            os.environ["QT_MAC_DISABLE_FOREGROUND_APPLICATION_TRANSFORM"] = "1"
            AppKit.NSApplication.sharedApplication().setActivationPolicy_(
                AppKit.NSApplicationActivationPolicyAccessory
            )
            app = QApplication(sys.argv)
            app.setQuitOnLastWindowClosed(False)
            app.setApplicationName("Xe labs Startup")
            controller = Controller(
                app,
                url,
                secret,
                os.getenv("AGENT_PROMPT", ScreenRequest.model_fields["prompt"].default),
                os.getenv("AGENT_HOTKEY", "cmd+f8"),
                hotkeys_enabled=bool(ApplicationServices.AXIsProcessTrusted()),
            )
            # Retain controller for the entire Qt event loop lifetime.
            app.controller = controller
            request_watch = QTimer(app)
            request_watch.setInterval(250)
            request_watch.timeout.connect(
                lambda: poll_open_request(CONFIG_DIR / "open-request", controller.open_chat)
            )
            request_watch.start()
            app.request_watch = request_watch
            if "--show" in sys.argv:
                QTimer.singleShot(0, controller.open_chat)
            LOG.info("Assistant ready; shortcut=%s", os.getenv("AGENT_HOTKEY", "cmd+f8"))
            return app.exec()
        except Exception as exc:
            LOG.error("Client startup failed: %s", type(exc).__name__)
            return 1


if __name__ == "__main__":
    raise SystemExit(main())
