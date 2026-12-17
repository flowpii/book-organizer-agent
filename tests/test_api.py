# -*- coding: utf-8 -*-
"""HTTP API 测试：认证、SSE 对话/整理/确认、会话、报告、仪表盘、MCP 端点。"""
from __future__ import annotations

import unittest

from fastapi.testclient import TestClient

from backend.config import get_settings
from backend.main import app
from tests.helpers import TempEnvMixin, events_of, parse_sse


class ApiTests(TempEnvMixin, unittest.TestCase):
    def setUp(self) -> None:
        super().setUp()
        self.client = TestClient(app)
        self.client.__enter__()
        self.headers = {}

    def tearDown(self) -> None:
        try:
            self.client.__exit__(None, None, None)
        finally:
            super().tearDown()

    # ------------------------------------------------------------------ helpers
    def _login(self, username="student01", password="123456"):
        res = self.client.post(
            "/api/v1/auth/login", json={"username": username, "password": password}
        )
        self.assertEqual(res.status_code, 200, res.text)
        data = res.json()
        self.headers = {"Authorization": "Bearer " + data["access_token"]}
        return data

    def _stream(self, path, payload, *, auth=True):
        res = self.client.post(
            path, json=payload, headers=self.headers if auth else {},
        )
        self.assertEqual(res.status_code, 200, res.text)
        self.assertIn("text/event-stream", res.headers.get("content-type", ""))
        return parse_sse(res.text)

    # ------------------------------------------------------------------ tests
    def test_health_meta_and_auth(self):
        health = self.client.get("/api/health")
        self.assertEqual(health.status_code, 200)
        self.assertEqual(health.json()["status"], "ok")
        self.assertTrue(health.json()["auth_enabled"])

        meta = self.client.get("/api/v1/meta")
        self.assertEqual(meta.status_code, 200)
        body = meta.json()
        self.assertEqual(body["app_name"], "BookAgent")
        self.assertTrue(body["auth_enabled"])
        self.assertFalse(body["llm_enabled"])
        self.assertEqual(len(body["agents"]), 2)
        self.assertEqual({s["name"] for s in body["mcp_servers"]}, {"douban", "files"})
        self.assertEqual(len(body["demo_accounts"]), 2)
        self.assertEqual(body["default_options"]["max_tags"], 3)
        self.assertIn(".epub", body["supported_extensions"])

        self.assertEqual(self.client.get("/api/v1/sessions").status_code, 401)
        bad_token = self.client.get(
            "/api/v1/sessions", headers={"Authorization": "Bearer not-a-token"}
        )
        self.assertEqual(bad_token.status_code, 401)
        wrong = self.client.post(
            "/api/v1/auth/login", json={"username": "student01", "password": "bad"}
        )
        self.assertEqual(wrong.status_code, 401)
        self.assertIn("用户名或密码错误", wrong.json()["detail"])

        data = self._login()
        self.assertEqual(data["token_type"], "bearer")
        self.assertEqual(data["user"]["username"], "student01")
        self.assertEqual(data["user"]["display_name"], "同学")
        me = self.client.get("/api/v1/auth/me", headers=self.headers)
        self.assertEqual(me.status_code, 200)
        self.assertEqual(me.json()["user"]["user_id"], "u_student01")
        self.assertTrue(me.json()["auth_enabled"])
        self.assertEqual(len(me.json()["demo_accounts"]), 2)

        missing = self.client.get("/api/nope")
        self.assertEqual(missing.status_code, 404)

    def test_organize_stream_pending_confirm_and_reports(self):
        root = self.make_books()
        self._login()
        events = self._stream("/api/v1/organize/stream", {
            "directory": str(root), "auto_confirm": False, "message": "帮我整理这个目录",
        })
        routing = events_of(events, "routing_decision")[0]
        self.assertEqual(routing["agent_type"], "organizer")
        self.assertEqual(routing["agent_display"], "图书整理 Agent")
        self.assertEqual(len(events_of(events, "item")), 4)
        plan = events_of(events, "plan")[0]["plan"]
        self.assertEqual(plan["total"], 4)
        self.assertEqual(len(events_of(events, "interrupt")), 1)
        meta = events_of(events, "meta")[-1]
        self.assertTrue(meta["pending_confirmation"])
        done = events_of(events, "done")[-1]
        self.assertTrue(done["interrupted"])
        sid = done["session_id"]
        self.assertTrue(sid.startswith("sess_"))

        pending = self.client.get("/api/v1/chat/pending/%s" % sid, headers=self.headers)
        self.assertEqual(pending.status_code, 200)
        pending_body = pending.json()["pending_confirmation"]
        self.assertIn("即将整理目录", pending_body["prompt"])
        self.assertEqual(pending_body["plan"]["total"], 4)

        detail = self.client.get("/api/v1/sessions/%s" % sid, headers=self.headers).json()
        self.assertEqual(detail["session"]["user_id"], "u_student01")
        self.assertEqual(len(detail["messages"]), 1)
        self.assertEqual(detail["messages"][0]["content"], "帮我整理这个目录")
        self.assertIsNotNone(detail["pending_confirmation"])
        self.assertIsNone(detail["latest_report"])

        self.assertEqual(
            self.client.get("/api/v1/reports", headers=self.headers).json()["total"], 0
        )

        confirm_events = self._stream("/api/v1/chat/confirm", {
            "session_id": sid, "action": "confirm",
        })
        report = events_of(confirm_events, "report")[0]["report"]
        rid = report["id"]
        self.assertEqual(report["summary"]["moved"], 1)
        self.assertEqual(report["summary"]["copied"], 2)
        self.assertIn("整理完成", "".join(
            e["content"] for e in events_of(confirm_events, "token")))
        meta2 = events_of(confirm_events, "meta")[-1]
        self.assertFalse(meta2["pending_confirmation"])
        self.assertEqual(meta2["report_id"], rid)
        self.assertEqual(events_of(confirm_events, "done")[-1]["report_id"], rid)

        # 文件已整理
        self.assertTrue((root / "童话/小王子 - 圣埃克苏佩里.epub").is_file())
        self.assertTrue((root / "小说/活着 - 余华.epub").is_file())
        self.assertTrue((root / "科幻/三体 - 刘慈欣.epub").is_file())
        self.assertTrue((root / "不存在的书 - 无名.pdf").is_file())

        # 会话详情：消息 2 条、最新报告、无待确认
        detail2 = self.client.get("/api/v1/sessions/%s" % sid, headers=self.headers).json()
        self.assertEqual(len(detail2["messages"]), 2)
        self.assertEqual(detail2["messages"][1]["agent_type"], "organizer")
        self.assertIn("整理完成", detail2["messages"][1]["content"])
        self.assertIsNone(detail2["pending_confirmation"])
        self.assertEqual(detail2["latest_report"]["id"], rid)
        self.assertNotIn("report", detail2["latest_report"])
        pending2 = self.client.get("/api/v1/chat/pending/%s" % sid, headers=self.headers)
        self.assertIsNone(pending2.json()["pending_confirmation"])

        # 报告列表与详情
        reports = self.client.get("/api/v1/reports", headers=self.headers).json()
        self.assertEqual(reports["total"], 1)
        self.assertEqual(reports["reports"][0]["id"], rid)
        self.assertIn("小说", reports["reports"][0]["categories"])
        report_detail = self.client.get("/api/v1/reports/%s" % rid, headers=self.headers)
        self.assertEqual(report_detail.status_code, 200)
        record = report_detail.json()["report"]
        self.assertIn("# 图书整理报告", record["markdown"])
        self.assertEqual(record["report"]["summary"]["total"], 4)
        self.assertEqual(
            self.client.get("/api/v1/reports/rep_missing", headers=self.headers).status_code,
            404,
        )

        # 仪表盘
        dash = self.client.get("/api/v1/dashboard", headers=self.headers).json()
        self.assertEqual(dash["stats"]["reports"], 1)
        self.assertEqual(dash["stats"]["books_total"], 4)
        self.assertEqual(dash["stats"]["moved"], 1)
        self.assertEqual(dash["stats"]["copied"], 2)
        self.assertEqual(dash["stats"]["category_count"], 5)
        self.assertEqual(len(dash["stats"]["recent_reports"]), 1)
        self.assertEqual(len(dash["agents"]), 2)
        self.assertEqual(len(dash["mcp_servers"]), 2)

        # 重复确认：无待确认计划
        again = self._stream("/api/v1/chat/confirm", {"session_id": sid, "action": "confirm"})
        self.assertIn("没有待确认", events_of(again, "error")[0]["message"])

    def test_chat_pipeline_organize_and_explain(self):
        root = self.make_books()
        self._login()
        events = self._stream("/api/v1/chat/stream", {
            "session_id": "pipe_api", "message": "整理 %s 并解读" % root,
        })
        routing = events_of(events, "routing_decision")[0]
        self.assertEqual(routing["agent_type"], "organizer")
        self.assertEqual(routing["execution_mode"], "pipeline")
        self.assertEqual(routing["pipeline"], "organize_and_explain")
        self.assertTrue(events_of(events, "interrupt") == [])
        self.assertTrue(events_of(events, "plan"))
        self.assertTrue(events_of(events, "report"))
        tokens = "".join(e["content"] for e in events_of(events, "token"))
        self.assertIn("整理完成", tokens)
        self.assertIn("本次整理解读", tokens)
        meta = events_of(events, "meta")[-1]
        self.assertEqual(meta["execution_mode"], "pipeline")
        self.assertEqual(meta["pipeline"], "organize_and_explain")
        self.assertFalse(meta["pending_confirmation"])
        self.assertIsNotNone(meta["report_id"])
        done = events_of(events, "done")[-1]
        self.assertEqual(done["session_id"], "pipe_api")
        self.assertFalse(done["interrupted"])
        self.assertTrue((root / "小说/活着 - 余华.epub").is_file())
        self.assertTrue((root / "童话/小王子 - 圣埃克苏佩里.epub").is_file())

        detail = self.client.get("/api/v1/sessions/pipe_api", headers=self.headers).json()
        roles = [(m["role"], m["agent_type"]) for m in detail["messages"]]
        self.assertIn(("user", "organizer"), roles)
        self.assertEqual(
            [r for r in roles if r[0] == "assistant"],
            [("assistant", "organizer"), ("assistant", "librarian")],
        )

        # 继续基于报告提问
        ask = self._stream("/api/v1/chat/stream", {
            "session_id": "pipe_api", "message": "哪些书没有匹配到分类？",
        })
        self.assertEqual(events_of(ask, "routing_decision")[0]["agent_type"], "librarian")
        answer = "".join(e["content"] for e in events_of(ask, "token"))
        self.assertIn("不存在的书 - 无名.pdf", answer)

    def test_chat_prefilter_clarify_and_validation(self):
        self._login()
        events = self._stream("/api/v1/chat/stream", {
            "session_id": "pre1", "message": "你好",
        })
        routing = events_of(events, "routing_decision")[0]
        self.assertEqual(routing["agent_type"], "assistant")
        self.assertIn("你好", "".join(e["content"] for e in events_of(events, "token")))
        meta = events_of(events, "meta")[-1]
        self.assertEqual(meta["agent_type"], "assistant")
        self.assertFalse(meta["pending_confirmation"])
        detail = self.client.get("/api/v1/sessions/pre1", headers=self.headers).json()
        self.assertEqual([m["role"] for m in detail["messages"]], ["user", "assistant"])

        clarify = self._stream("/api/v1/chat/stream", {"message": "帮我整理图书"})
        routing2 = events_of(clarify, "routing_decision")[0]
        self.assertEqual(routing2["agent_type"], "organizer")
        self.assertEqual(routing2["execution_mode"], "clarify")
        text = "".join(e["content"] for e in events_of(clarify, "token"))
        self.assertIn("目录路径", text)
        done = events_of(clarify, "done")[-1]
        self.assertTrue(done["session_id"])
        self.assertFalse(done["interrupted"])

        librarian = self._stream("/api/v1/chat/stream", {
            "session_id": "fresh_api", "message": "刚才整理了多少本？",
        })
        self.assertEqual(events_of(librarian, "routing_decision")[0]["agent_type"], "librarian")
        self.assertIn(
            "还没有可用的整理报告",
            "".join(e["content"] for e in events_of(librarian, "token")),
        )

        bad = self.client.post(
            "/api/v1/chat/stream", json={"message": ""}, headers=self.headers
        )
        self.assertEqual(bad.status_code, 422)
        bad_dir = self.client.post(
            "/api/v1/organize/stream", json={"directory": "   "}, headers=self.headers
        )
        self.assertEqual(bad_dir.status_code, 400)

    def test_sessions_crud_and_ownership(self):
        self._login("student01", "123456")
        created = self.client.post(
            "/api/v1/sessions", json={"title": "我的书库"}, headers=self.headers
        )
        self.assertEqual(created.status_code, 200)
        sid = created.json()["session"]["id"]
        self.assertTrue(sid.startswith("sess_"))
        self.assertEqual(created.json()["session"]["title"], "我的书库")

        listed = self.client.get("/api/v1/sessions", headers=self.headers).json()
        self.assertIn(sid, [s["id"] for s in listed["sessions"]])

        patched = self.client.patch(
            "/api/v1/sessions/%s" % sid, json={"title": "新标题"}, headers=self.headers
        )
        self.assertEqual(patched.status_code, 200)
        self.assertEqual(patched.json()["session"]["title"], "新标题")

        # 其他用户无法访问会话 / 报告
        admin_login = self.client.post(
            "/api/v1/auth/login", json={"username": "admin", "password": "admin123"}
        ).json()
        admin_headers = {"Authorization": "Bearer " + admin_login["access_token"]}
        self.assertEqual(
            self.client.get("/api/v1/sessions/%s" % sid, headers=admin_headers).status_code,
            404,
        )
        self.assertEqual(
            self.client.delete("/api/v1/sessions/%s" % sid, headers=admin_headers).status_code,
            404,
        )

        deleted = self.client.delete("/api/v1/sessions/%s" % sid, headers=self.headers)
        self.assertEqual(deleted.status_code, 200)
        self.assertTrue(deleted.json()["ok"])
        self.assertEqual(
            self.client.get("/api/v1/sessions/%s" % sid, headers=self.headers).status_code,
            404,
        )
        missing = self.client.patch(
            "/api/v1/sessions/sess_missing", json={"title": "x"}, headers=self.headers
        )
        self.assertEqual(missing.status_code, 404)

    def test_mcp_http_endpoints(self):
        listed = self.client.get("/mcp")
        self.assertEqual(listed.status_code, 200)
        self.assertEqual(
            [s["name"] for s in listed.json()["servers"]], ["douban", "files"]
        )

        init = self.client.post("/mcp/files", json={
            "jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {},
        }).json()
        self.assertEqual(init["result"]["serverInfo"]["name"], "BookAgent-files")

        tools = self.client.post("/mcp/files", json={
            "jsonrpc": "2.0", "id": 2, "method": "tools/list",
        }).json()
        names = {t["name"] for t in tools["result"]["tools"]}
        self.assertIn("scan_books", names)
        self.assertIn("execute_book", names)

        root = self.make_books(files=["小王子 - 圣埃克苏佩里.epub"])
        called = self.client.post("/mcp/files", json={
            "jsonrpc": "2.0", "id": 3, "method": "tools/call",
            "params": {"name": "scan_books", "arguments": {"directory": str(root)}},
        }).json()
        self.assertFalse(called["result"]["isError"])
        self.assertEqual(called["result"]["structuredContent"]["count"], 1)

        bad = self.client.post("/mcp/files", json={
            "jsonrpc": "2.0", "id": 4, "method": "tools/call",
            "params": {"name": "plan_book", "arguments": {"directory": str(root)}},
        }).json()
        self.assertTrue(bad["result"]["isError"])

        unknown_method = self.client.post("/mcp/files", json={
            "jsonrpc": "2.0", "id": 5, "method": "nope",
        }).json()
        self.assertEqual(unknown_method["error"]["code"], -32601)
        unknown_server = self.client.post("/mcp/nope", json={
            "jsonrpc": "2.0", "id": 6, "method": "tools/list",
        }).json()
        self.assertEqual(unknown_server["error"]["code"], -32601)

    def test_auth_disabled_uses_local_user(self):
        settings = get_settings()
        settings.auth_enabled = False
        meta = self.client.get("/api/v1/meta").json()
        self.assertFalse(meta["auth_enabled"])
        self.assertEqual(meta["demo_accounts"], [])

        sessions = self.client.get("/api/v1/sessions")
        self.assertEqual(sessions.status_code, 200)
        self.assertEqual(sessions.json()["sessions"], [])

        root = self.make_books(files=["小王子 - 圣埃克苏佩里.epub"])
        res = self.client.post("/api/v1/organize/stream", json={
            "directory": str(root), "auto_confirm": True,
        })
        self.assertEqual(res.status_code, 200)
        events = parse_sse(res.text)
        report = events_of(events, "report")[0]["report"]
        self.assertEqual(report["summary"]["moved"], 1)
        self.assertTrue((root / "童话/小王子 - 圣埃克苏佩里.epub").is_file())
        dash = self.client.get("/api/v1/dashboard").json()
        self.assertEqual(dash["stats"]["reports"], 1)
        detail = self.client.get(
            "/api/v1/sessions/%s" % events_of(events, "done")[-1]["session_id"]
        ).json()
        self.assertEqual(detail["session"]["user_id"], "local")


if __name__ == "__main__":
    unittest.main()
