# -*- coding: utf-8 -*-
"""FastAPI 依赖：当前登录用户。"""
from __future__ import annotations

from typing import Any, Dict, Optional

from fastapi import Header, HTTPException, status

from ..auth.security import decode_access_token
from ..config import get_settings
from ..core.exceptions import AuthError

LOCAL_USER = {
    "user_id": "local",
    "username": "local",
    "display_name": "本地用户",
    "role": "admin",
}


def get_current_user(authorization: Optional[str] = Header(default=None)) -> Dict[str, Any]:
    settings = get_settings()
    if not settings.auth_enabled:
        return dict(LOCAL_USER)

    if not authorization or not authorization.lower().startswith("bearer "):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="未登录或缺少访问令牌",
            headers={"WWW-Authenticate": "Bearer"},
        )
    token = authorization.split(" ", 1)[1].strip()
    try:
        payload = decode_access_token(token)
    except AuthError as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=str(exc),
            headers={"WWW-Authenticate": "Bearer"},
        )
    return {
        "user_id": str(payload.get("sub")),
        "username": str(payload.get("username") or ""),
        "display_name": str(payload.get("display_name") or payload.get("username") or ""),
        "role": str(payload.get("role") or "user"),
    }
