import asyncio
import base64
import json
import time
from urllib.parse import urlencode

import httpx
import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa

from chatgpt_auth import (
    ISSUER,
    PLAN_SCOPE,
    AuthError,
    TokenStore,
    read_private,
    save_private,
    validate_callback,
    validate_identity,
)
from server import BridgeFault, Settings, VisionRouter
from test_bridge import synthetic_request


def credentials(path, **changes):
    record = {
        "client_id": "oaiapp_test",
        "subject": "user_test",
        "scopes": [PLAN_SCOPE],
        "access_token": "access-test",
        "refresh_token": "refresh-test",
        "expires_at": time.time() + 3600,
    }
    record.update(changes)
