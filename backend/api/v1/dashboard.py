# -*- coding: utf-8 -*-
"""仪表盘接口：整理统计、最近报告、Agent 与 MCP Server 信息。"""
from __future__ import annotations

from typing import Any, Dict

from fastapi import APIRouter, Depends

from ...core.orchestrator import AGENT_DISPLAY, AgentType
from ...db import store
from ...mcp import get_tool_client
from ..deps import get_current_user

router = APIRouter()


@router.get("")
def dashboard(user: Dict[str, Any] = Depends(get_current_user)) -> Dict[str, Any]:
    user_id = str(user.get("user_id") or "local")
    stats = store.dashboard_stats(user_id)
    agents = [
        {
            "type": AgentType.ORGANIZER.value,
            "display_name": AGENT_DISPLAY[AgentType.ORGANIZER],
            "description": "扫描目录、豆瓣匹配分类、生成计划并等待确认后执行移动/复制",
        },
        {
            "type": AgentType.LIBRARIAN.value,
            "display_name": AGENT_DISPLAY[AgentType.LIBRARIAN],
            "description": "基于整理报告回答分类分布、未匹配明细、分类原因等问题",
        },
    ]
    return {
        "stats": stats,
        "agents": agents,
        "mcp_servers": get_tool_client().servers(),
    }
