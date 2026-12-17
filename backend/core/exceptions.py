# -*- coding: utf-8 -*-
"""统一异常体系。"""
from __future__ import annotations


class BookAgentError(Exception):
    """项目基础异常。"""


class AgentExecutionError(BookAgentError):
    """Agent 图执行失败。"""


class ToolError(BookAgentError):
    """MCP 工具调用失败。"""


class IntentRouteError(BookAgentError):
    """意图路由失败。"""


class PipelineError(BookAgentError):
    """多 Agent Pipeline 执行失败。"""


class AuthError(BookAgentError):
    """认证/鉴权失败。"""


class StoreError(BookAgentError):
    """持久化失败。"""
