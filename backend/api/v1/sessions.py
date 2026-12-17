# -*- coding: utf-8 -*-
"""会话管理接口：列表、详情（含消息与待确认计划）、新建、删除。"""
from __future__ import annotations

from typing import Any, Dict, Optional

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field

from ...core.orchestrator import get_orchestrator
from ...db import store
from ..deps import get_current_user
from .sse import new_session_id

router = APIRouter()


class CreateSessionRequest(BaseModel):
    title: str = Field(default="", max_length=80)


class UpdateSessionRequest(BaseModel):
    title: str = Field(min_length=1, max_length=80)


def _require_session(session_id: str, user_id: str) -> Dict[str, Any]:
    session = store.get_session(session_id)
    if session is None or session.get("user_id") != user_id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="会话不存在")
    return session


@router.get("")
def list_sessions(
    limit: int = 50, user: Dict[str, Any] = Depends(get_current_user)
) -> Dict[str, Any]:
    user_id = str(user.get("user_id") or "local")
    return {"sessions": store.list_sessions(user_id, limit=max(1, min(int(limit), 200)))}


@router.post("")
def create_session(
    body: Optional[CreateSessionRequest] = None,
    user: Dict[str, Any] = Depends(get_current_user),
) -> Dict[str, Any]:
    user_id = str(user.get("user_id") or "local")
    session_id = new_session_id()
    title = (body.title if body else "") or "新会话"
    session = store.ensure_session(session_id, user_id, title=title)
    return {"session": session}


@router.get("/{session_id}")
async def get_session_detail(
    session_id: str, user: Dict[str, Any] = Depends(get_current_user)
) -> Dict[str, Any]:
    user_id = str(user.get("user_id") or "local")
    session = _require_session(session_id, user_id)
    messages = store.get_messages(session_id)
    pending = await get_orchestrator().get_pending_confirmation(user_id, session_id)
    latest = store.get_latest_report(session_id=session_id, user_id=user_id)
    latest_summary = None
    if latest is not None:
        latest_summary = {k: v for k, v in latest.items() if k not in ("report", "markdown")}
    return {
        "session": session,
        "messages": messages,
        "pending_confirmation": pending,
        "latest_report": latest_summary,
    }


@router.patch("/{session_id}")
def update_session(
    session_id: str,
    body: UpdateSessionRequest,
    user: Dict[str, Any] = Depends(get_current_user),
) -> Dict[str, Any]:
    user_id = str(user.get("user_id") or "local")
    _require_session(session_id, user_id)
    store.update_session_title(session_id, body.title)
    return {"session": store.get_session(session_id)}


@router.delete("/{session_id}")
def delete_session(
    session_id: str, user: Dict[str, Any] = Depends(get_current_user)
) -> Dict[str, Any]:
    user_id = str(user.get("user_id") or "local")
    _require_session(session_id, user_id)
    ok = store.delete_session(session_id, user_id)
    return {"ok": bool(ok)}
