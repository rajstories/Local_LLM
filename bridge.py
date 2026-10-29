"""Versioned wire protocol and shared, bounded HTTPS transport (Python 3.12+)."""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import ipaddress
import re
import secrets
import time
from enum import StrEnum
from typing import Literal
from urllib.parse import urlsplit
from uuid import UUID, uuid4

import httpx
from pydantic import BaseModel, ConfigDict, Field, model_validator

MAX_JPEG_BYTES = 384 * 1024
MAX_BODY_BYTES = 540 * 1024
MAX_RESPONSE_BYTES = 96 * 1024
MAX_OUTPUT_TOKENS = 2048
NETWORK_DEADLINE = 25.0
CLOCK_SKEW_SECONDS = 60


class ErrorCode(StrEnum):
    DEVICE_BUSY = "DEVICE_BUSY"
    TOKEN_LIMIT_EXCEEDED = "TOKEN_LIMIT_EXCEEDED"
    IMAGE_CORRUPTION = "IMAGE_CORRUPTION"
    UPSTREAM_TIMEOUT = "UPSTREAM_TIMEOUT"
    UPSTREAM_UNAVAILABLE = "UPSTREAM_UNAVAILABLE"
    AUTH_FAILED = "AUTH_FAILED"
    REPLAY_DETECTED = "REPLAY_DETECTED"
    INVALID_REQUEST = "INVALID_REQUEST"
    PAYLOAD_TOO_LARGE = "PAYLOAD_TOO_LARGE"
    NETWORK_ERROR = "NETWORK_ERROR"
    INTERNAL_ERROR = "INTERNAL_ERROR"


class ChatTurn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    role: Literal["user", "assistant"]
    content: str = Field(min_length=1, max_length=24000)


class ScreenRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    version: Literal[1] = 1
    request_id: UUID = Field(default_factory=uuid4)
    mode: Literal["analyze", "probe", "chat"] = "analyze"
    image_base64: str | None = Field(default=None, min_length=4, max_length=4 * ((MAX_JPEG_BYTES + 2) // 3))
    mime_type: Literal["image/jpeg"] = "image/jpeg"
