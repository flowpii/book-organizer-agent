# -*- coding: utf-8 -*-
"""认证接口：登录 / 当前用户。"""
from __future__ import annotations

from typing import Any, Dict

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field

from ...auth.security import create_access_token, verify_password
from ...config import get_settings
from ...db import store
from ..deps import get_current_user

router = APIRouter()


class LoginRequest(BaseModel):
    username: str = Field(min_length=1, max_length=64)
    password: str = Field(min_length=1, max_length=128)


@router.post("/login")
def login(body: LoginRequest) -> Dict[str, Any]:
    settings = get_settings()
    creds = store.get_user_credentials(body.username.strip())
    if creds is None or not verify_password(body.password, creds["password_hash"]):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="用户名或密码错误",
        )
    token = create_access_token(
        user_id=creds["user_id"], username=creds["username"], role=creds["role"]
    )
    return {
        "access_token": token,
        "token_type": "bearer",
        "expires_in": settings.token_ttl_hours * 3600,
        "user": {
            "user_id": creds["user_id"],
            "username": creds["username"],
            "display_name": creds["display_name"],
            "role": creds["role"],
        },
    }


@router.get("/me")
def me(user: Dict[str, Any] = Depends(get_current_user)) -> Dict[str, Any]:
    settings = get_settings()
    profile = store.get_user_by_id(user.get("user_id", "")) if settings.auth_enabled else None
    if profile is None:
        profile = dict(user)
    return {
        "user": profile,
        "auth_enabled": settings.auth_enabled,
        "demo_accounts": [
            {"username": "student01", "password": "123456", "display_name": "同学"},
            {"username": "admin", "password": "admin123", "display_name": "管理员"},
        ] if settings.auth_enabled else [],
    }
