# -*- coding: utf-8 -*-
"""LangGraph 对话记忆（Checkpointer）管理。

参考 EduAgent 的 MemorySaver：按会话线程保存图状态，支持 interrupt / resume 的
Human-in-the-Loop 人工确认。这里用 LangGraph 自带的 InMemorySaver（进程内）。
"""
from __future__ import annotations

from typing import Any, Dict, Optional

try:  # LangGraph >= 0.2.x
    from langgraph.checkpoint.memory import InMemorySaver as _Saver  # type: ignore
except Exception:  # pragma: no cover - 兼容旧版本命名
    from langgraph.checkpoint.memory import MemorySaver as _Saver  # type: ignore

from .logger import get_logger

logger = get_logger(__name__)

_savers: Dict[str, Any] = {}


def build_thread_id(user_id: str, session_id: str) -> str:
    return "user_%s_session_%s" % (user_id or "local", session_id or "default")


def thread_config(user_id: str, session_id: str) -> Dict[str, Any]:
    return {"configurable": {"thread_id": build_thread_id(user_id, session_id)}}


def get_memory_saver(agent_type: str = "default") -> Any:
    """按 Agent 类型获取单例 Checkpointer（Organizer 与 Librarian 各自独立）。"""
    key = str(agent_type or "default")
    saver = _savers.get(key)
    if saver is None:
        saver = _Saver()
        _savers[key] = saver
        logger.debug("memory.saver_created | agent=%s", key)
    return saver


def reset_memory_savers() -> None:
    """清空全部进程内会话状态（测试用）。"""
    _savers.clear()
