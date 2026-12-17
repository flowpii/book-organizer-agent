# -*- coding: utf-8 -*-
"""Librarian Agent 状态定义。"""
from __future__ import annotations

from typing import Any, Dict, List, Optional, TypedDict


class LibrarianState(TypedDict, total=False):
    user_id: str
    session_id: str
    message: str
    record_user_message: bool
    preferred_report_id: Optional[str]

    stage: str
    memory: str
    intent: str
    report: Optional[Dict[str, Any]]
    recent_reports: List[Dict[str, Any]]
    context: Dict[str, Any]
    answer: str
    response: str
    error: Optional[str]


def build_librarian_state(
    *,
    user_id: str,
    session_id: str,
    message: str,
    preferred_report_id: Optional[str] = None,
    record_user_message: bool = True,
) -> Dict[str, Any]:
    return {
        "user_id": str(user_id),
        "session_id": str(session_id),
        "message": str(message or "").strip(),
        "record_user_message": bool(record_user_message),
        "preferred_report_id": preferred_report_id,
        "stage": "start",
        "recent_reports": [],
        "context": {},
        "answer": "",
        "response": "",
        "error": None,
    }
