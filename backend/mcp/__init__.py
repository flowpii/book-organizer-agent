# -*- coding: utf-8 -*-
"""MCP 层：工具注册、豆瓣查询工具、文件整理工具。"""
from .registry import ToolRegistry, get_registry, registry  # noqa: F401
from .client import (  # noqa: F401
    McpDoubanClient,
    McpToolClient,
    get_tool_client,
)

__all__ = [
    "ToolRegistry",
    "registry",
    "get_registry",
    "McpToolClient",
    "McpDoubanClient",
    "get_tool_client",
]
