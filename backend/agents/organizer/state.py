# -*- coding: utf-8 -*-
"""Organizer Agent 的 LangGraph 状态定义。"""
from __future__ import annotations

from typing import Any, Dict, List, Optional, TypedDict


class OrganizerState(TypedDict, total=False):
    # 请求上下文
    user_id: str
    session_id: str
    message: str
    record_user_message: bool
    directory: str
    options: Dict[str, Any]
    auto_confirm: bool

    # 运行过程
    stage: str
    started_at: str
    memory: str
    resolved_dir: str
    files: List[str]
    items: List[Dict[str, Any]]
    category_groups: List[Dict[str, Any]]
    warnings: List[str]
    actions_preview: Dict[str, Any]
    plan: Optional[Dict[str, Any]]
    confirmation: str

    # 执行与结果
    execution: Dict[str, Any]
    report: Optional[Dict[str, Any]]
    report_id: Optional[str]
    markdown: str
    response: str
    error: Optional[str]
    memory_note: str


def build_initial_state(
    *,
    user_id: str,
    session_id: str,
    directory: str,
    message: str = "",
    options: Optional[Dict[str, Any]] = None,
    auto_confirm: Optional[bool] = None,
    record_user_message: bool = True,
) -> Dict[str, Any]:
    from .options import normalize_options

    opts = normalize_options(options)
    if auto_confirm is not None:
        opts["auto_confirm"] = bool(auto_confirm)
    return {
        "user_id": str(user_id),
        "session_id": str(session_id),
        "message": message or ("请整理目录 %s" % directory),
        "record_user_message": bool(record_user_message),
        "directory": str(directory or "").strip(),
        "options": opts,
        "auto_confirm": bool(opts.get("auto_confirm", False)),
        "stage": "start",
        "items": [],
        "warnings": [],
        "execution": {},
        "error": None,
        "response": "",
        "memory_note": "",
    }
