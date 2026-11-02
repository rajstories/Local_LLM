"""Authenticated screen bridge. Run behind TLS with one Uvicorn worker.

Configuration is loaded at lifespan startup, never on module import. No request
images, prompts, API keys, or provider error bodies are logged or persisted.
"""

from __future__ import annotations

import asyncio
import base64
import binascii
import hashlib
import hmac
import io
import json
import logging
import os
import re
import sqlite3
import time
import warnings
from contextlib import asynccontextmanager
from dataclasses import dataclass
from pathlib import Path

import httpx
from dotenv import load_dotenv
from fastapi import APIRouter, FastAPI, Request
from fastapi.responses import JSONResponse
from PIL import Image, UnidentifiedImageError
from pydantic import ValidationError
from starlette.concurrency import run_in_threadpool
from starlette.requests import ClientDisconnect

from bridge import (
    CLOCK_SKEW_SECONDS,
    MAX_BODY_BYTES,
    MAX_JPEG_BYTES,
    ErrorCode,
    ScreenRequest,
    ScreenResponse,
    limited_response,
    secret_bytes,
    signature,
    validate_url,
)
from chatgpt_auth import RESOURCE, AuthError, TokenStore

LOG = logging.getLogger("screen_agent")
Image.MAX_IMAGE_PIXELS = 4_000_000


class BridgeFault(Exception):
    def __init__(self, code: ErrorCode, message: str, status: int, retryable: bool = False):
        super().__init__(message)
        self.code, self.message, self.status, self.retryable = code, message, status, retryable


@dataclass(frozen=True)
class Settings:
    secret: bytes
    provider: str
    model: str
    api_key: str
    base_url: str
    nonce_db: str
    concurrency: int = 2
    upstream_timeout: float = 6.0
