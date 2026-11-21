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
