# -*- coding: utf-8 -*-
"""统一对话接口（SSE）：意图路由 → Organizer / Librarian / 流水线；HitL 确认恢复。"""
from __future__ import annotations

from typing import Any, Dict, Optional

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field

from ...core import orchestrator as orch_module
from ...core.orchestrator import (
    AgentRequest,
    AgentType,
    Orchestrator,
    get_orchestrator,
    prefilter_message,
)
from ...db import store
from ..deps import get_current_user
from .sse import normalize_session_id, sse_response

router = APIRouter()


class ChatRequest(BaseModel):
    session_id: Optional[str] = None
    message: str = Field(min_length=1, max_length=4000)
    options: Dict[str, Any] = Field(default_factory=dict)
    preferred_report_id: Optional[str] = None


class ConfirmRequest(BaseModel):
    session_id: str = Field(min_length=1, max_length=64)
    action: str = Field(default="cancel", max_length=32)


async def _prefilter_events(
    *, user_id: str, session_id: str, message: str, reply: str
) -> Any:
    """简单问候/能力咨询：直接返回模板回复并保存消息，不调用 Agent。"""
    try:
        store.ensure_session(session_id, user_id, title=message[:40])
        if message:
            store.append_message(session_id, user_id, "user", message, agent_type="assistant")
        if reply:
            store.append_message(session_id, user_id, "assistant", reply, agent_type="assistant")
    except Exception:
        pass
    orchestrator = get_orchestrator()
    yield {
        "type": "routing_decision",
        "agent_type": AgentType.ASSISTANT.value,
        "agent_display": "智能助手",
        "confidence": 1.0,
        "reason": "问候 / 能力咨询（预过滤，无需路由到 Agent）",
        "execution_mode": "single",
        "directory": None,
        "options": {},
        "pipeline": None,
    }
    yield {"type": "token", "content": reply}
    yield orchestrator._meta(session_id=session_id, agent_type=AgentType.ASSISTANT.value)
    yield orchestrator._done(session_id)


@router.post("/stream")
async def chat_stream(
    body: ChatRequest, user: Dict[str, Any] = Depends(get_current_user)
):
    message = body.message.strip()
    if not message:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="消息不能为空")
    user_id = str(user.get("user_id") or "local")
    session_id = normalize_session_id(body.session_id)

    reply = prefilter_message(message)
    if reply is not None:
        return sse_response(
            _prefilter_events(user_id=user_id, session_id=session_id, message=message, reply=reply)
        )

    request = AgentRequest(
        message=message,
        session_id=session_id,
        user_id=user_id,
        options=body.options or {},
        preferred_report_id=body.preferred_report_id,
    )
    return sse_response(get_orchestrator().stream(request))


@router.post("/confirm")
async def chat_confirm(
    body: ConfirmRequest, user: Dict[str, Any] = Depends(get_current_user)
):
    """确认/取消挂起的整理计划（恢复 LangGraph interrupt）。"""
    session_id = body.session_id.strip()
    user_id = str(user.get("user_id") or "local")
    return sse_response(
        get_orchestrator().stream_confirm(
            user_id=user_id, session_id=session_id, action=body.action
        )
    )


@router.get("/pending/{session_id}")
async def pending_confirmation(
    session_id: str, user: Dict[str, Any] = Depends(get_current_user)
) -> Dict[str, Any]:
    user_id = str(user.get("user_id") or "local")
    pending = await get_orchestrator().get_pending_confirmation(user_id, session_id)
    return {"session_id": session_id, "pending_confirmation": pending}
