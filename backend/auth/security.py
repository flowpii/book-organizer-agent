# -*- coding: utf-8 -*-
"""密码哈希与轻量 JWT（HMAC-SHA256），仅依赖标准库。"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import time
from typing import Any, Dict

from ..config import get_settings
from ..core.exceptions import AuthError

_PBKDF2_ITERATIONS = 120000


def _b64url_encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _b64url_decode(text: str) -> bytes:
    padding = "=" * (-len(text) % 4)
    return base64.urlsafe_b64decode(text + padding)


def hash_password(password: str, *, salt: str = None) -> str:
    salt_hex = salt or os.urandom(16).hex()
    digest = hashlib.pbkdf2_hmac(
        "sha256", str(password).encode("utf-8"), bytes.fromhex(salt_hex), _PBKDF2_ITERATIONS
    )
    return "pbkdf2_sha256$%d$%s$%s" % (_PBKDF2_ITERATIONS, salt_hex, digest.hex())


def verify_password(password: str, stored: str) -> bool:
    try:
        algo, iterations, salt_hex, expected = str(stored).split("$", 3)
        if algo != "pbkdf2_sha256":
            return False
        digest = hashlib.pbkdf2_hmac(
            "sha256", str(password).encode("utf-8"), bytes.fromhex(salt_hex), int(iterations)
        )
        return hmac.compare_digest(digest.hex(), expected)
    except (ValueError, TypeError):
        return False


def create_access_token(user_id: str, username: str, role: str = "user") -> str:
    settings = get_settings()
    now = int(time.time())
    header = {"alg": "HS256", "typ": "JWT"}
    payload = {
        "sub": str(user_id),
        "username": username,
        "role": role,
        "iat": now,
        "exp": now + int(settings.token_ttl_hours) * 3600,
    }
    head_b64 = _b64url_encode(json.dumps(header, separators=(",", ":")).encode("utf-8"))
    body_b64 = _b64url_encode(
        json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    )
    signing_input = ("%s.%s" % (head_b64, body_b64)).encode("ascii")
    signature = hmac.new(
        settings.jwt_secret.encode("utf-8"), signing_input, hashlib.sha256
    ).digest()
    return "%s.%s.%s" % (head_b64, body_b64, _b64url_encode(signature))


def decode_access_token(token: str) -> Dict[str, Any]:
    settings = get_settings()
    try:
        head_b64, body_b64, sig_b64 = str(token).split(".")
    except ValueError:
        raise AuthError("无效的访问令牌")
    signing_input = ("%s.%s" % (head_b64, body_b64)).encode("ascii")
    expected = hmac.new(
        settings.jwt_secret.encode("utf-8"), signing_input, hashlib.sha256
    ).digest()
    try:
        actual = _b64url_decode(sig_b64)
    except Exception:
        raise AuthError("无效的访问令牌")
    if not hmac.compare_digest(expected, actual):
        raise AuthError("令牌签名校验失败")
    try:
        payload = json.loads(_b64url_decode(body_b64).decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        raise AuthError("无法解析访问令牌")
    if not isinstance(payload, dict) or not payload.get("sub"):
        raise AuthError("访问令牌内容不完整")
    if int(payload.get("exp", 0)) < int(time.time()):
        raise AuthError("访问令牌已过期，请重新登录")
    return payload
