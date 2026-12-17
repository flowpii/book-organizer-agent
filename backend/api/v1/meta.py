# -*- coding: utf-8 -*-
"""元信息接口（登录页 / 前端初始化使用，无需登录）。"""
from __future__ import annotations

from typing import Any, Dict

from fastapi import APIRouter

from ...agents.organizer.options import public_options
from ...config import get_settings
from ...core.llm_factory import llm_enabled
from ...core.orchestrator import AGENT_DISPLAY, AgentType
from ...db.store import SEED_USERS
from ...mcp import get_tool_client

router = APIRouter()


@router.get("")
def meta() -> Dict[str, Any]:
    settings = get_settings()
    try:
        from book_organizer.filename_parser import SUPPORTED_EXTENSIONS

        extensions = sorted(SUPPORTED_EXTENSIONS)
    except Exception:
        extensions = []
    return {
        "app_name": settings.app_name,
        "version": settings.app_version,
        "env": settings.app_env,
        "auth_enabled": settings.auth_enabled,
        "llm_enabled": llm_enabled(),
        "demo_accounts": [
            {"username": username, "password": password, "display_name": display, "role": role}
            for _user_id, username, password, display, role in SEED_USERS
        ] if settings.auth_enabled else [],
        "agents": [
            {
                "type": AgentType.ORGANIZER.value,
                "display_name": AGENT_DISPLAY[AgentType.ORGANIZER],
                "description": "扫描目录 → 豆瓣匹配 → 生成计划 → 人工确认 → 移动/复制 → 报告",
            },
            {
                "type": AgentType.LIBRARIAN.value,
                "display_name": AGENT_DISPLAY[AgentType.LIBRARIAN],
                "description": "基于整理报告回答分类、未匹配、原因与历史等问题",
            },
        ],
        "mcp_servers": get_tool_client().servers(),
        "default_options": public_options(settings.default_options()),
        "supported_extensions": extensions,
    }
