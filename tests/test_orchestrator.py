# -*- coding: utf-8 -*-
"""编排层测试：意图路由、选项提取、预过滤、澄清、整理并解读流水线。"""
from __future__ import annotations

import unittest

from backend.core.orchestrator import (
    AgentRequest,
    ExecutionMode,
    get_orchestrator,
    extract_directory,
    extract_options,
    prefilter_message,
    route_request,
)
from tests.helpers import AsyncTempTestCase, events_of


class RouteRuleTests(unittest.TestCase):
    def test_extract_directory_variants(self):
        self.assertEqual(extract_directory('整理 "D:\\My Books" 里的书'), "D:\\My Books")
        self.assertEqual(extract_directory("请整理 D:\\Books。"), "D:\\Books")
        self.assertEqual(extract_directory("整理 /tmp/books 里的电子书"), "/tmp/books")
        self.assertEqual(extract_directory("整理 ~/books"), "~/books")
        self.assertEqual(extract_directory("整理 ./books"), "./books")
        self.assertEqual(extract_directory("整理 \\\\server\\share\\books"), "\\\\server\\share\\books")
        self.assertIsNone(extract_directory("为什么《活着》分到这些分类？"))
        self.assertIsNone(extract_directory("https://example.com/books"))

    def test_extract_options(self):
        opts = extract_options(
            "最多2个分类 保留源文件 未匹配的放到未分类 跳过冲突 直接执行 刷新缓存"
        )
        self.assertEqual(opts["max_tags"], 2)
        self.assertTrue(opts["keep_source"])
        self.assertEqual(opts["unmatched_dir"], "未分类")
        self.assertEqual(opts["on_conflict"], "skip")
        self.assertTrue(opts["auto_confirm"])
        self.assertTrue(opts["refresh"])

        opts2 = extract_options("不限标签数量 不删除源文件 未匹配的放到「待分类」 覆盖 按标签顺序 只处理pdf,epub")
        self.assertEqual(opts2["max_tags"], 0)
        self.assertTrue(opts2["keep_source"])
        self.assertEqual(opts2["unmatched_dir"], "待分类")
        self.assertEqual(opts2["on_conflict"], "overwrite")
        self.assertEqual(opts2["strategy"], "top")
        self.assertEqual(opts2["extensions"], "pdf,epub")

    def test_prefilter(self):
        self.assertIn("你好", prefilter_message("你好！"))
        self.assertIn("不客气", prefilter_message("谢谢"))
        self.assertIn("图书整理助手", prefilter_message("你是谁"))
        self.assertIsNone(prefilter_message("整理 D:\\Books"))
        self.assertIsNone(prefilter_message("为什么《活着》分到这些分类？"))

    def test_route_organizer_with_options(self):
        req = AgentRequest(
            message='整理 "D:\\My Books" 最多2个分类 保留源文件 未匹配的放到未分类 跳过冲突 直接执行',
            session_id="s1",
        )
        decision = route_request(req)
        self.assertEqual(decision["agent_type"].value, "organizer")
        self.assertEqual(decision["execution_mode"], ExecutionMode.SINGLE.value)
        self.assertEqual(decision["directory"], "D:\\My Books")
        self.assertEqual(decision["options"]["max_tags"], 2)
        self.assertTrue(decision["options"]["keep_source"])
        self.assertEqual(decision["options"]["unmatched_dir"], "未分类")
        self.assertEqual(decision["options"]["on_conflict"], "skip")
        self.assertTrue(decision["options"]["auto_confirm"])

    def test_route_organizer_accepts_structured_directory(self):
        req = AgentRequest(message="", directory="D:\\Books", options={"max_tags": 1})
        decision = route_request(req)
        self.assertEqual(decision["agent_type"].value, "organizer")
        self.assertEqual(decision["directory"], "D:\\Books")
        self.assertEqual(decision["options"]["max_tags"], 1)

    def test_route_librarian(self):
        decision = route_request(AgentRequest(message="为什么《活着》分到这些分类？"))
        self.assertEqual(decision["agent_type"].value, "librarian")
        self.assertEqual(decision["execution_mode"], ExecutionMode.SINGLE.value)
        self.assertIn("分类原因", decision["reason"])
        self.assertIsNone(decision["directory"])

    def test_route_clarify_when_directory_missing(self):
        for text in ("帮我整理图书", "整理并解读", "把图书分类"):
            decision = route_request(AgentRequest(message=text))
            self.assertEqual(decision["agent_type"].value, "organizer", text)
            self.assertEqual(decision["execution_mode"], ExecutionMode.CLARIFY.value, text)
            self.assertIn("目录路径", decision["clarify"])

    def test_route_report_question_not_organize(self):
        for text in (
            "整理报告",
            "请告诉我为什么《活着》分到这些分类",
            "帮我整理一下报告",
            "刚才整理了多少本？有哪些分类目录？",
            "整理结果怎么样",
        ):
            decision = route_request(AgentRequest(message=text))
            self.assertEqual(decision["agent_type"].value, "librarian", text)

    def test_route_pipeline(self):
        decision = route_request(AgentRequest(message="整理 D:\\Books 并告诉我结果"))
        self.assertEqual(decision["agent_type"].value, "organizer")
        self.assertEqual(decision["execution_mode"], ExecutionMode.PIPELINE.value)
        self.assertEqual(decision["pipeline"], "organize_and_explain")
        self.assertTrue(decision["options"]["auto_confirm"])
        self.assertEqual(decision["directory"], "D:\\Books")

    def test_route_pipeline_requires_directory(self):
        decision = route_request(AgentRequest(message="整理并解读"))
        self.assertEqual(decision["execution_mode"], ExecutionMode.CLARIFY.value)


class PipelineTests(AsyncTempTestCase):
    async def test_handle_pipeline_organizes_and_explains(self):
        root = self.make_books()
        orch = get_orchestrator()
        response = await orch.handle(AgentRequest(
            message="整理 %s 并解读" % root, session_id="pipe1", user_id="u1",
        ))
        self.assertEqual(response.agent_type, "organizer")
        self.assertEqual(response.execution_mode, "pipeline")
        self.assertIsNotNone(response.report_id)
        self.assertIsNone(response.error)
        self.assertIn("整理完成", response.content)
        self.assertIn("本次整理解读", response.content)
        # 整理已自动执行
        self.assertFalse((root / "小王子 - 圣埃克苏佩里.epub").exists())
        self.assertTrue((root / "童话/小王子 - 圣埃克苏佩里.epub").is_file())
        self.assertTrue((root / "小说/活着 - 余华.epub").is_file())
        self.assertTrue((root / "科幻/三体 - 刘慈欣.epub").is_file())
        self.assertTrue((root / "不存在的书 - 无名.pdf").is_file())
        # 消息落库：用户 1 条 + 整理回复 + 解读回复
        messages = __import__("backend.db.store", fromlist=["store"]).get_messages("pipe1")
        roles = [(m["role"], m["agent_type"]) for m in messages]
        self.assertIn(("user", "organizer"), roles)
        self.assertEqual([r for r in roles if r[0] == "assistant"],
                         [("assistant", "organizer"), ("assistant", "librarian")])

    async def test_stream_pipeline_events(self):
        root = self.make_books()
        orch = get_orchestrator()
        events = []
        async for event in orch.stream(AgentRequest(
            message="整理 %s，然后总结一下" % root, session_id="pipe2", user_id="u1",
        )):
            events.append(event)
        routing = events_of(events, "routing_decision")[0]
        self.assertEqual(routing["execution_mode"], "pipeline")
        self.assertTrue(events_of(events, "plan"))
        self.assertTrue(events_of(events, "report"))
        tokens = "".join(e["content"] for e in events_of(events, "token"))
        self.assertIn("整理完成", tokens)
        self.assertIn("本次整理解读", tokens)
        self.assertFalse(events_of(events, "interrupt"))
        meta = events_of(events, "meta")[-1]
        self.assertFalse(meta["pending_confirmation"])
        self.assertEqual(meta["pipeline"], "organize_and_explain")
        self.assertEqual(events_of(events, "done")[-1]["interrupted"], False)


if __name__ == "__main__":
    unittest.main()
