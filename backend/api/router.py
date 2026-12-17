# -*- coding: utf-8 -*-
"""聚合 /api/v1 下的全部路由。"""
from __future__ import annotations

from fastapi import APIRouter

from .v1 import auth, chat, dashboard, meta, organize, reports, sessions

api_router = APIRouter()
api_router.include_router(auth.router, prefix="/auth", tags=["auth"])
api_router.include_router(chat.router, prefix="/chat", tags=["chat"])
api_router.include_router(organize.router, prefix="/organize", tags=["organize"])
api_router.include_router(sessions.router, prefix="/sessions", tags=["sessions"])
api_router.include_router(reports.router, prefix="/reports", tags=["reports"])
api_router.include_router(dashboard.router, prefix="/dashboard", tags=["dashboard"])
api_router.include_router(meta.router, prefix="/meta", tags=["meta"])
