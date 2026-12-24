"""Encryption and legacy defaults for stored MCP connection settings."""

import base64
import hashlib
import json

from cryptography.fernet import Fernet

from ..config import Settings
from ..storage import McpServer


def cipher(settings: Settings) -> Fernet:
    key = hashlib.sha256((settings.secret() + ":mcp-config-v1").encode()).digest()
    return Fernet(base64.urlsafe_b64encode(key))


def encrypt(settings: Settings, config: dict) -> str:
    return cipher(settings).encrypt(json.dumps(config).encode()).decode()


def decrypt(settings: Settings, item: McpServer) -> dict:
    config = json.loads(cipher(settings).decrypt(item.encrypted_config.encode()))
    config.setdefault("transport", "streamable-http")
    config.setdefault("toolLoading", "eager")
    return config
