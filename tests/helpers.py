# -*- coding: utf-8 -*-
"""测试公共工具：临时数据目录、假豆瓣客户端、SSE 解析。"""
from __future__ import annotations

import json
import re
import shutil
import tempfile
import unittest
from pathlib import Path
from typing import Any, Dict, List, Optional
from unittest.mock import patch

from backend.classification.pipeline import (
    reset_classification_cache,
    reset_label_cache,
)
from backend.config import get_settings
from backend.core.memory import reset_memory_savers
from backend.db import store
from backend.mcp.douban_server import DoubanToolService, reset_default_service


def default_catalog() -> Dict[str, Any]:
    return {
        "活着": {
            "suggestions": [{
                "subject_id": "1001", "title": "活着", "author": "余华", "year": "2012",
                "url": "https://book.douban.com/subject/1001/",
            }],
            "tags": {"1001": ["小说", "中国文学", "余华", "当代文学", "人生"]},
        },
        "三体": {
            "suggestions": [{
                "subject_id": "1002", "title": "三体", "author": "刘慈欣", "year": "2008",
                "url": "https://book.douban.com/subject/1002/",
            }],
            "tags": {"1002": ["科幻", "刘慈欣", "小说", "雨果奖"]},
        },
        "银河帝国": {
            "suggestions": [{
                "subject_id": "1003", "title": "银河帝国", "author": "阿西莫夫", "year": "2013",
                "url": "https://book.douban.com/subject/1003/",
            }],
            "tags": {"1003": ["科幻", "小说", "经典"]},
        },
        "小王子": {
            "suggestions": [{
                "subject_id": "1004", "title": "小王子", "author": "圣埃克苏佩里", "year": "2003",
                "url": "https://book.douban.com/subject/1004/",
            }],
            "tags": {"1004": ["童话", "法国", "圣埃克苏佩里"]},
        },
        "无标签的书": {
            "suggestions": [{
                "subject_id": "1005", "title": "无标签的书", "author": "某人", "year": "2020",
                "url": "https://book.douban.com/subject/1005/",
            }],
            "tags": {},
        },
    }


DEFAULT_FILES = [
    "活着 - 余华.epub",
    "三体 - 刘慈欣.epub",
    "小王子 - 圣埃克苏佩里.epub",
    "不存在的书 - 无名.pdf",
]


class FakeDoubanClient:
    """模拟豆瓣客户端：不访问网络，按书名子串返回预设候选与标签。"""

    def __init__(
        self,
        catalog: Optional[Dict[str, Any]] = None,
        *,
        fail_queries: Optional[List[str]] = None,
        isbn_map: Optional[Dict[str, Any]] = None,
    ) -> None:
        self.catalog = catalog if catalog is not None else default_catalog()
        self.fail_queries = set(fail_queries or [])
        self.calls: List[Any] = []
        if isbn_map is None:
            from book_organizer.models import IsbnLookup

            isbn_map = {"9787536692930": IsbnLookup(subject_id="1002", title="三体")}
        self.isbn_map = isbn_map

    def search(self, query: str):
        from book_organizer.douban import DoubanError
        from book_organizer.models import Suggestion

        self.calls.append(("search", query))
        if query in self.fail_queries:
            raise DoubanError("模拟网络错误: %s" % query)
        for key, entry in self.catalog.items():
            if key == query or key in query or query in key:
                return [Suggestion(**item) for item in entry.get("suggestions", [])]
        return []

    def get_tags(self, subject_id: str) -> List[str]:
        self.calls.append(("tags", str(subject_id)))
        for entry in self.catalog.values():
            tags = entry.get("tags", {})
            if str(subject_id) in tags:
                return list(tags[str(subject_id)])
        return []

    def lookup_isbn(self, isbn: str):
        self.calls.append(("isbn", str(isbn)))
        return self.isbn_map.get(str(isbn))

    def close(self) -> None:
        return None


class TempEnvMixin:
    """为每个测试准备临时 data 目录、数据库、内存 saver 与假豆瓣服务。"""

    auth_enabled = True

    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="book_agent_test_"))
        settings = get_settings()
        self._old_data_dir = settings.data_dir
        self._old_auth = settings.auth_enabled
        self._old_llm = settings.llm_enabled
        self._old_web = getattr(settings, "classification_web_enabled", True)
        self._old_timeout = getattr(settings, "classification_source_timeout", 4.0)
        settings.data_dir = self.tmp / "data"
        settings.auth_enabled = self.auth_enabled
        settings.llm_enabled = False
        reset_memory_savers()
        reset_default_service()
        reset_classification_cache()
        reset_label_cache()
        store.init_db()
        self.fake = FakeDoubanClient()
        self.service_patch = patch(
            "backend.agents.organizer.nodes.build_douban_service",
            side_effect=lambda opts: DoubanToolService(client=self.fake),
        )
        self.service_patch.start()

    def tearDown(self) -> None:
        self.service_patch.stop()
        reset_memory_savers()
        reset_default_service()
        reset_classification_cache()
        reset_label_cache()
        settings = get_settings()
        settings.data_dir = self._old_data_dir
        settings.auth_enabled = self._old_auth
        settings.llm_enabled = self._old_llm
        settings.classification_web_enabled = self._old_web
        settings.classification_source_timeout = self._old_timeout
        shutil.rmtree(str(self.tmp), ignore_errors=True)

    def make_books(self, name: str = "books", files: Optional[List[str]] = None) -> Path:
        root = self.tmp / name
        root.mkdir(parents=True, exist_ok=True)
        for filename in (files if files is not None else DEFAULT_FILES):
            (root / filename).write_bytes(("content of %s" % filename).encode("utf-8"))
        return root


class AsyncTempTestCase(TempEnvMixin, unittest.IsolatedAsyncioTestCase):
    pass


async def collect_events(agen) -> List[Dict[str, Any]]:
    events: List[Dict[str, Any]] = []
    async for event in agen:
        events.append(event)
    return events


def events_of(events: List[Dict[str, Any]], kind: str) -> List[Dict[str, Any]]:
    return [e for e in events if e.get("type") == kind]


def parse_sse(text: str) -> List[Dict[str, Any]]:
    events: List[Dict[str, Any]] = []
    for block in re.split(r"\r?\n\r?\n", text or ""):
        data_lines = []
        for line in block.splitlines():
            if line.startswith("data:"):
                data_lines.append(line[len("data:"):].strip())
        if data_lines:
            payload = "\n".join(data_lines)
            try:
                events.append(json.loads(payload))
            except ValueError:
                events.append({"type": "_raw", "data": payload})
    return events
