# -*- coding: utf-8 -*-
"""豆瓣 MCP Server：search_books / get_book_tags / lookup_isbn。"""
from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar
from typing import Any, Dict, Iterator, List, Optional

from ..config import get_settings
from ..core.logger import get_logger
from .registry import registry

logger = get_logger(__name__)

SERVER_NAME = "douban"


class DoubanToolService:
    """持有一次整理任务使用的 DoubanClient 配置（缓存、延时、重试等）。"""

    def __init__(
        self,
        *,
        client: Any = None,
        cache: Any = None,
        delay: float = 1.5,
        timeout: float = 15.0,
        retries: int = 3,
        refresh: bool = False,
    ) -> None:
        self._client = client
        self._own_client = client is None
        self.cache = cache
        self.delay = max(0.0, float(delay))
        self.timeout = float(timeout)
        self.retries = max(0, int(retries))
        self.refresh = bool(refresh)

    @property
    def client(self) -> Any:
        if self._client is None:
            from book_organizer.douban import DoubanClient

            self._client = DoubanClient(
                cache=self.cache,
                delay=self.delay,
                timeout=self.timeout,
                retries=self.retries,
                refresh=self.refresh,
            )
        return self._client

    def close(self) -> None:
        if self._client is not None and self._own_client:
            try:
                self._client.close()
            except Exception:
                pass
        self._client = None


_current_service: ContextVar[Optional[DoubanToolService]] = ContextVar(
    "book_agent_douban_service", default=None
)
_default_service: Optional[DoubanToolService] = None


def build_douban_service(options: Dict[str, Any]) -> DoubanToolService:
    """根据整理选项创建本次任务使用的豆瓣工具服务。"""
    settings = get_settings()
    no_cache = bool(options.get("no_cache"))
    cache = None
    if not no_cache:
        from book_organizer.cache import JsonCache

        cache = JsonCache(options.get("cache_file") or settings.cache_file)
    return DoubanToolService(
        cache=cache,
        delay=float(options.get("delay", settings.default_delay)),
        timeout=float(options.get("timeout", settings.default_timeout)),
        retries=int(options.get("retries", settings.default_retries)),
        refresh=bool(options.get("refresh", False)),
    )


@contextmanager
def use_douban_service(service: DoubanToolService) -> Iterator[DoubanToolService]:
    token = _current_service.set(service)
    try:
        yield service
    finally:
        _current_service.reset(token)


def get_douban_service() -> DoubanToolService:
    """取当前任务绑定的服务；外部 MCP 调用未绑定时使用默认服务。"""
    service = _current_service.get()
    if service is not None:
        return service
    global _default_service
    if _default_service is None:
        _default_service = build_douban_service({})
    return _default_service


def reset_default_service() -> None:
    global _default_service
    if _default_service is not None:
        _default_service.close()
    _default_service = None


# ---------------------------------------------------------------------- 工具实现
def tool_search_books(query: str) -> List[Dict[str, Any]]:
    """按书名搜索豆瓣图书候选。"""
    query = str(query or "").strip()
    if not query:
        return []
    results = get_douban_service().client.search(query)
    return [item.to_dict() for item in results]


def tool_get_book_tags(subject_id: str) -> List[str]:
    """获取指定豆瓣图书条目的用户标签（按热度排序，最多 20 个）。"""
    subject_id = str(subject_id or "").strip()
    if not subject_id:
        return []
    return list(get_douban_service().client.get_tags(subject_id))


def tool_lookup_isbn(isbn: str) -> Optional[Dict[str, str]]:
    """通过 ISBN 精确查找豆瓣图书条目。"""
    isbn = str(isbn or "").strip()
    if not isbn:
        return None
    lookup = get_douban_service().client.lookup_isbn(isbn)
    if lookup is None:
        return None
    return {"subject_id": lookup.subject_id, "title": lookup.title}


def register(reg=None) -> None:
    reg = reg or registry
    reg.register_server(SERVER_NAME, "豆瓣图书查询 MCP Server（搜索 / 标签 / ISBN）")
    reg.register(
        SERVER_NAME,
        "search_books",
        "按书名或关键词搜索豆瓣图书，返回候选条目列表（id/title/author/year/url）。",
        {
            "type": "object",
            "properties": {"query": {"type": "string", "description": "搜索关键词，通常是书名"}},
            "required": ["query"],
        },
        tool_search_books,
    )
    reg.register(
        SERVER_NAME,
        "get_book_tags",
        "获取豆瓣图书条目的用户标签列表，用于推导分类目录。",
        {
            "type": "object",
            "properties": {"subject_id": {"type": "string", "description": "豆瓣图书条目 ID"}},
            "required": ["subject_id"],
        },
        tool_get_book_tags,
    )
    reg.register(
        SERVER_NAME,
        "lookup_isbn",
        "通过 ISBN 精确查询豆瓣图书条目，返回 subject_id 与书名。",
        {
            "type": "object",
            "properties": {"isbn": {"type": "string", "description": "ISBN-10 或 ISBN-13"}},
            "required": ["isbn"],
        },
        tool_lookup_isbn,
    )


register()
