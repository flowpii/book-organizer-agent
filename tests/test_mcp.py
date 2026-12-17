# -*- coding: utf-8 -*-
"""MCP 工具层测试：工具列表、文件工具、JSON-RPC 协议、路径安全。"""
from __future__ import annotations

import unittest

from backend.core.exceptions import ToolError
from backend.mcp import McpDoubanClient, get_registry, get_tool_client
from tests.helpers import TempEnvMixin


class McpToolTests(TempEnvMixin, unittest.TestCase):
    def test_servers_and_tools_registered(self):
        reg = get_registry()
        names = [s["name"] for s in reg.servers()]
        self.assertEqual(names, ["douban", "files"])
        douban_tools = {t["name"] for t in reg.list_tools("douban")}
        self.assertEqual(douban_tools, {"search_books", "get_book_tags", "lookup_isbn"})
        file_tools = {t["name"] for t in reg.list_tools("files")}
        self.assertEqual(file_tools, {"resolve_directory", "scan_books", "plan_book", "execute_book"})
        for spec in reg.list_tools():
            self.assertIn("description", spec)
            self.assertEqual(spec["inputSchema"]["type"], "object")

    def test_scan_and_plan_book(self):
        root = self.make_books(files=["小王子 - 圣埃克苏佩里.epub", "note.md"])
        tools = get_tool_client()
        scan = tools.call("files.scan_books", {"directory": str(root)})
        self.assertTrue(scan["ok"])
        self.assertEqual(scan["files"], ["小王子 - 圣埃克苏佩里.epub"])
        plan = tools.call("files.plan_book", {
            "directory": str(root),
            "filename": "小王子 - 圣埃克苏佩里.epub",
            "categories": ["童话", "文学"],
        })
        self.assertTrue(plan["feasible"])
        self.assertEqual(plan["mode"], "copy")
        self.assertEqual([t["dest"] for t in plan["targets"]],
                         ["童话/小王子 - 圣埃克苏佩里.epub", "文学/小王子 - 圣埃克苏佩里.epub"])
        self.assertTrue((root / "小王子 - 圣埃克苏佩里.epub").is_file())
        self.assertFalse((root / "童话").exists())

    def test_execute_book_single_move_and_multi_copy(self):
        root = self.make_books(files=["小王子 - 圣埃克苏佩里.epub", "活着 - 余华.epub"])
        tools = get_tool_client()
        single = tools.call("files.execute_book", {
            "directory": str(root), "filename": "小王子 - 圣埃克苏佩里.epub",
            "categories": ["童话"],
        })
        self.assertEqual(single["status"], "moved")
        self.assertFalse((root / "小王子 - 圣埃克苏佩里.epub").exists())
        self.assertTrue((root / "童话/小王子 - 圣埃克苏佩里.epub").is_file())

        multi = tools.call("files.execute_book", {
            "directory": str(root), "filename": "活着 - 余华.epub",
            "categories": ["小说", "中国文学"],
        })
        self.assertEqual(multi["status"], "copied")
        self.assertTrue(multi["removed_source"])
        self.assertFalse((root / "活着 - 余华.epub").exists())
        self.assertTrue((root / "小说/活着 - 余华.epub").is_file())
        self.assertTrue((root / "中国文学/活着 - 余华.epub").is_file())

    def test_keep_source_copies_without_deleting(self):
        root = self.make_books(files=["小王子 - 圣埃克苏佩里.epub"])
        result = get_tool_client().call("files.execute_book", {
            "directory": str(root), "filename": "小王子 - 圣埃克苏佩里.epub",
            "categories": ["童话"], "keep_source": True,
        })
        self.assertEqual(result["status"], "copied")
        self.assertFalse(result["removed_source"])
        self.assertTrue((root / "小王子 - 圣埃克苏佩里.epub").is_file())
        self.assertTrue((root / "童话/小王子 - 圣埃克苏佩里.epub").is_file())

    def test_missing_directory_and_bad_filename(self):
        tools = get_tool_client()
        missing = tools.call("files.resolve_directory", {"directory": str(self.tmp / "nope")})
        self.assertFalse(missing["ok"])
        self.assertIn("不存在", missing["error"])
        root = self.make_books()
        with self.assertRaises(ToolError):
            tools.call("files.plan_book", {
                "directory": str(root), "filename": "../secret.epub", "categories": ["小说"],
            })
        with self.assertRaises(ToolError):
            tools.call("files.plan_book", {
                "directory": str(root), "filename": "not-exists.epub", "categories": ["小说"],
            })
        unknown = tools.call("files.resolve_directory", {"directory": str(self.tmp)})
        self.assertTrue(unknown["ok"])

    def test_mcp_douban_client_adapter(self):
        from backend.mcp.douban_server import DoubanToolService, use_douban_service

        service = DoubanToolService(client=self.fake)
        client = McpDoubanClient(get_tool_client())
        with use_douban_service(service):
            results = client.search("活着")
            self.assertEqual(results[0].subject_id, "1001")
            self.assertEqual(client.search("完全没有的书"), [])
            tags = client.get_tags("1001")
            self.assertIn("小说", tags)
            lookup = client.lookup_isbn("9787536692930")
            self.assertEqual(lookup.subject_id, "1002")

    def test_jsonrpc_protocol(self):
        reg = get_registry()
        init = reg.jsonrpc("files", {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}})
        self.assertEqual(init["id"], 1)
        self.assertIn("serverInfo", init["result"])
        listed = reg.jsonrpc("douban", {"jsonrpc": "2.0", "id": 2, "method": "tools/list"})
        names = [t["name"] for t in listed["result"]["tools"]]
        self.assertIn("search_books", names)
        root = self.make_books(files=["小王子 - 圣埃克苏佩里.epub"])
        called = reg.jsonrpc("files", {
            "jsonrpc": "2.0", "id": 3, "method": "tools/call",
            "params": {"name": "scan_books", "arguments": {"directory": str(root)}},
        })
        self.assertFalse(called["result"]["isError"])
        self.assertEqual(called["result"]["structuredContent"]["count"], 1)
        bad = reg.jsonrpc("files", {
            "jsonrpc": "2.0", "id": 4, "method": "tools/call",
            "params": {"name": "plan_book", "arguments": {"directory": str(root)}},
        })
        # 缺少必填参数 → 工具错误以 isError 返回，不抛异常
        self.assertTrue(bad["result"]["isError"])
        unknown_method = reg.jsonrpc("files", {"jsonrpc": "2.0", "id": 5, "method": "nope"})
        self.assertEqual(unknown_method["error"]["code"], -32601)
        unknown_server = reg.jsonrpc("nope", {"jsonrpc": "2.0", "id": 6, "method": "tools/list"})
        self.assertEqual(unknown_server["error"]["code"], -32601)

    def test_jsonrpc_douban_tools(self):
        from backend.mcp.douban_server import DoubanToolService, use_douban_service

        reg = get_registry()
        service = DoubanToolService(client=self.fake)
        with use_douban_service(service):
            res = reg.jsonrpc("douban", {
                "jsonrpc": "2.0", "id": 7, "method": "tools/call",
                "params": {"name": "search_books", "arguments": {"query": "三体"}},
            })
        self.assertFalse(res["result"]["isError"])
        items = res["result"]["structuredContent"]
        self.assertEqual(items[0]["subject_id"], "1002")


if __name__ == "__main__":
    unittest.main()
