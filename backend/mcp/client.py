# -*- coding: utf-8 -*-
"""MCP 工具客户端，以及把 MCP 豆瓣工具适配成 book_organizer.DoubanClient 的适配器。"""
from __future__ import annotations

from typing import Any, Dict, List, Optional

from .registry import ToolRegistry, get_registry


class McpToolClient:
    """Agent 节点调用 MCP 工具的统一入口。"""

    def __init__(self, registry: Optional[ToolRegistry] = None) -> None:
        self.registry = registry or get_registry()

    def call(self, name: str, arguments: Optional[Dict[str, Any]] = None) -> Any:
        return self.registry.call(name, arguments or {})

    def list_tools(self, server: Optional[str] = None) -> List[Dict[str, Any]]:
        return self.registry.list_tools(server)

    def servers(self) -> List[Dict[str, Any]]:
        return self.registry.servers()


_tool_client: Optional[McpToolClient] = None


def get_tool_client() -> McpToolClient:
    global _tool_client
    if _tool_client is None:
        _tool_client = McpToolClient(get_registry())
    return _tool_client


class McpDoubanClient:
    """实现 engine Classifier 所需的豆瓣客户端接口（search / get_tags / lookup_isbn）。

    真正的请求由 MCP 工具 douban.search_books / douban.get_book_tags / douban.lookup_isbn 完成，
    这样图书分类逻辑不直接依赖豆瓣网络层，便于测试与替换。
    """

    def __init__(self, tool_client: Optional[McpToolClient] = None) -> None:
        self.tools = tool_client or get_tool_client()

    def search(self, query: str):
        from book_organizer.models import Suggestion

        raw = self.tools.call("douban.search_books", {"query": query}) or []
        return [Suggestion.from_dict(item) for item in raw if isinstance(item, dict)]

    def get_tags(self, subject_id: str) -> List[str]:
        raw = self.tools.call("douban.get_book_tags", {"subject_id": str(subject_id)}) or []
        return [str(tag) for tag in raw if str(tag).strip()]

    def lookup_isbn(self, isbn: str):
        from book_organizer.models import IsbnLookup

        raw = self.tools.call("douban.lookup_isbn", {"isbn": str(isbn)})
        if not raw:
            return None
        return IsbnLookup(
            subject_id=str(raw.get("subject_id") or ""),
            title=str(raw.get("title") or ""),
        )

    def close(self) -> None:
        # 底层 DoubanClient 由 DoubanToolService 统一关闭
        return None
