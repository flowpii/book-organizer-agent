# -*- coding: utf-8 -*-
"""SSE 响应封装：把事件 dict 流编码为 text/event-stream。"""
from __future__ import annotations

import asyncio
import json
import re
import uuid
from typing import Any, AsyncIterator, Dict, Optional

from sse_starlette.sse import EventSourceResponse

from ...core.logger import get_logger
from ...core.orchestrator import Orchestrator

logger = get_logger(__name__)

_SESSION_RE = re.compile(r"^[A-Za-z0-9_\-]{1,64}$")


def new_session_id() -> str:
    return "sess_%s" % uuid.uuid4().hex[:12]


def normalize_session_id(raw: Optional[str]) -> str:
    text = str(raw or "").strip()
    if text and _SESSION_RE.match(text):
        return text
    return new_session_id()


def _encode(event: Dict[str, Any]) -> str:
    return json.dumps(event, ensure_ascii=False, default=str)


def sse_response(events: AsyncIterator[Dict[str, Any]], *, ping: int = 15000) -> EventSourceResponse:
    async def event_generator() -> AsyncIterator[Dict[str, str]]:
        try:
            async for event in events:
                if not isinstance(event, dict):
                    continue
                yield {"data": _encode(event)}
        except asyncio.CancelledError:
            # 客户端断开：让上层生成器正常关闭
            raise
        except Exception as exc:  # 系统层兜底：不把异常直接抛给前端
            logger.exception("sse.stream_failed")
            yield {"data": _encode({"type": "error", "message": "服务端处理失败：%s" % exc})}
            yield {"data": _encode({"type": "done", "interrupted": False, "error": str(exc)})}

    return EventSourceResponse(
        event_generator(),
        ping=ping,
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


def fallback_done(session_id: str, message: str) -> list:
    return [
        {"type": "error", "message": message},
        {"type": "done", "session_id": session_id, "interrupted": False, "error": message},
    ]


SINGLE_INSTANCE: Optional[Orchestrator] = None
