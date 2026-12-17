# -*- coding: utf-8 -*-
"""结构化整理接口（SSE）：直接以目录 + 选项调用 Organizer Agent。"""
from __future__ import annotations

from typing import Any, Dict, Optional

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field

from ...core.orchestrator import get_orchestrator
from ..deps import get_current_user
from .sse import normalize_session_id, sse_response

router = APIRouter()


class OrganizeRequest(BaseModel):
    session_id: Optional[str] = None
    directory: str = Field(min_length=1, max_length=1000)
    options: Dict[str, Any] = Field(default_factory=dict)
    auto_confirm: Optional[bool] = None
    message: str = ""


@router.post("/stream")
async def organize_stream(
    body: OrganizeRequest, user: Dict[str, Any] = Depends(get_current_user)
):
    directory = body.directory.strip()
    if not directory:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="目录路径不能为空")
    user_id = str(user.get("user_id") or "local")
    session_id = normalize_session_id(body.session_id)
    message = body.message.strip() or ("请整理目录 %s" % directory)
    events = get_orchestrator().stream_organize(
        user_id=user_id,
        session_id=session_id,
        directory=directory,
        message=message,
        options=body.options or {},
        auto_confirm=body.auto_confirm,
    )
    return sse_response(events)
