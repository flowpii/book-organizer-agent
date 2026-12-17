# -*- coding: utf-8 -*-
"""Librarian Agent 测试：基于整理报告回答分类/未匹配/原因/明细/历史等问题。"""
from __future__ import annotations

import unittest

from backend.core.orchestrator import AgentRequest, get_orchestrator
from backend.db import store
from tests.helpers import AsyncTempTestCase, collect_events, events_of


class LibrarianAgentTests(AsyncTempTestCase):
    def _orch(self):
        return get_orchestrator()

    async def _organize(self, root, session_id="org1", user_id="u1", options=None):
        events = await collect_events(self._orch().stream_organize(
            user_id=user_id, session_id=session_id, directory=str(root),
            options=options or {}, auto_confirm=True,
        ))
        report = events_of(events, "report")[0]["report"]
        return report

    async def _ask(self, message, *, session_id="lib1", user_id="u1", preferred_report_id=None):
        events = await collect_events(self._orch().stream(AgentRequest(
            message=message, session_id=session_id, user_id=user_id,
            preferred_report_id=preferred_report_id,
        )))
        routing = events_of(events, "routing_decision")[0]
        tokens = events_of(events, "token")
        text = "".join(t["content"] for t in tokens)
        return routing, text, tokens, events

    async def test_questions_after_organize(self):
        root = self.make_books()
        report = await self._organize(root, session_id="lib1")
        report_id = report["id"]

        routing, text, tokens, events = await self._ask(
            "刚才整理了多少本？", session_id="lib1",
        )
        self.assertEqual(routing["agent_type"], "librarian")
        self.assertEqual(routing["agent_display"], "图书问答 Agent")
        self.assertIn("最近一次整理汇总", text)
        self.assertIn("共 4 本图书", text)
        self.assertIn("已分类 3 本", text)
        self.assertIn(report_id, text)
        self.assertGreater(len(tokens), 1)
        self.assertEqual(events_of(events, "meta")[-1]["agent_type"], "librarian")
        self.assertEqual(events_of(events, "done")[-1]["interrupted"], False)

        routing, text, _, _ = await self._ask("有哪些分类目录？", session_id="lib1")
        self.assertEqual(routing["agent_type"], "librarian")
        self.assertIn("分类目录分布", text)
        self.assertIn("**小说**：2 本", text)
        self.assertIn("**童话**：1 本", text)
        self.assertIn("共 5 个分类目录", text)

        routing, text, _, _ = await self._ask("哪些书没有匹配到分类？", session_id="lib1")
        self.assertEqual(routing["agent_type"], "librarian")
        self.assertIn("不存在的书 - 无名.pdf", text)
        self.assertIn("未匹配", text)
        self.assertIn("保留在根目录", text)
        self.assertIn("共 1 本", text)
        self.assertNotIn("小王子", text)

        routing, text, _, _ = await self._ask("列出每本书的明细", session_id="lib1")
        self.assertEqual(routing["agent_type"], "librarian")
        self.assertIn("逐本明细（共 4 本）", text)
        for name in ("活着 - 余华.epub", "三体 - 刘慈欣.epub",
                     "小王子 - 圣埃克苏佩里.epub", "不存在的书 - 无名.pdf"):
            self.assertIn(name, text)
        self.assertIn("已移动", text)
        self.assertIn("已复制", text)
        self.assertIn("保持不变", text)

        routing, text, _, _ = await self._ask("查看历史报告", session_id="lib1")
        self.assertEqual(routing["agent_type"], "librarian")
        self.assertIn("最近的历史报告", text)
        self.assertIn(report_id, text)
        self.assertIn("共 4 本", text)

        routing, text, _, _ = await self._ask("解读一下本次整理结果", session_id="lib1")
        self.assertEqual(routing["agent_type"], "librarian")
        self.assertIn("本次整理解读", text)
        self.assertIn("整体情况", text)
        self.assertIn("分类分布", text)
        self.assertIn("多标签图书", text)
        self.assertIn("未处理", text)
        self.assertIn("建议", text)

    async def test_why_book_answer(self):
        root = self.make_books()
        await self._organize(root, session_id="lib2")

        routing, text, _, _ = await self._ask("为什么《活着》分到这些分类？", session_id="lib2")
        self.assertEqual(routing["agent_type"], "librarian")
        self.assertIn("分类原因", routing["reason"])
        self.assertIn("《活着》的分类说明", text)
        self.assertIn("1001", text)
        self.assertIn("小说 / 中国文学 / 余华 / 当代文学 / 人生", text)
        self.assertIn("小说 / 中国文学 / 当代文学", text)
        self.assertIn("smart", text)
        self.assertIn("多分类处理", text)
        self.assertIn("目标位置", text)
        self.assertIn("已复制", text)

        routing, text, _, _ = await self._ask("为什么《不存在的书》没分类？", session_id="lib2")
        self.assertEqual(routing["agent_type"], "librarian")
        self.assertIn("未匹配到足够相似的图书", text)
        self.assertIn("未匹配到豆瓣分类", text)

        routing, text, _, _ = await self._ask("为什么《红楼梦》分到这些分类？", session_id="lib2")
        self.assertEqual(routing["agent_type"], "librarian")
        self.assertIn("没有在最近一次整理报告", text)
        self.assertIn("红楼梦", text)

        routing, text, _, _ = await self._ask("为什么这本书分到这个分类？", session_id="lib2")
        self.assertEqual(routing["agent_type"], "librarian")
        self.assertIn("请告诉我想了解哪本书", text)

    async def test_help_and_no_report(self):
        routing, text, _, _ = await self._ask("怎么用", session_id="fresh1")
        self.assertEqual(routing["agent_type"], "librarian")
        self.assertIn("我是图书整理助手", text)
        self.assertIn("整理 <目录路径>", text)

        routing, text, _, _ = await self._ask("刚才整理了多少本？", session_id="fresh2")
        self.assertEqual(routing["agent_type"], "librarian")
        self.assertIn("还没有可用的整理报告", text)
        self.assertIn("请先让我整理一个本地图书目录", text)

        routing, text, _, _ = await self._ask("有哪些分类目录？", session_id="fresh2")
        self.assertIn("还没有可用的整理报告", text)

        routing, text, _, _ = await self._ask("查看历史报告", session_id="fresh2")
        self.assertIn("还没有历史整理报告", text)

        routing, text, _, _ = await self._ask("你好", session_id="fresh2")
        # 未经过 chat 预过滤时作为 overview 回答；空报告下给出帮助
        self.assertEqual(routing["agent_type"], "librarian")
        self.assertIn("我是图书整理助手", text)

    async def test_all_matched_has_no_unmatched(self):
        root = self.make_books(files=["小王子 - 圣埃克苏佩里.epub"])
        await self._organize(root, session_id="lib3")
        routing, text, _, _ = await self._ask("哪些书没有匹配到分类？", session_id="lib3")
        self.assertEqual(routing["agent_type"], "librarian")
        self.assertIn("所有图书都成功匹配并分类了", text)

    async def test_preferred_report_overrides_session_latest(self):
        root1 = self.make_books("books1", files=["小王子 - 圣埃克苏佩里.epub"])
        root2 = self.make_books("books2", files=["活着 - 余华.epub"])
        report1 = await self._organize(root1, session_id="lib4")
        await self._organize(root2, session_id="lib4")
        # 默认使用会话最新报告（books2）
        _, text_latest, _, _ = await self._ask("刚才整理了多少本？", session_id="lib4")
        self.assertIn("共 1 本图书", text_latest)
        self.assertIn(str(root2.resolve()), text_latest)
        # 指定报告时使用 report1
        _, text_pref, _, _ = await self._ask(
            "刚才整理了多少本？", session_id="lib4", preferred_report_id=report1["id"],
        )
        self.assertIn(report1["id"], text_pref)
        self.assertIn(str(root1.resolve()), text_pref)

    async def test_memory_and_messages_saved(self):
        root = self.make_books(files=["小王子 - 圣埃克苏佩里.epub"])
        await self._organize(root, session_id="lib5")
        before = len(store.get_messages("lib5"))
        await self._ask("有哪些分类目录？", session_id="lib5")
        messages = store.get_messages("lib5")
        self.assertEqual(len(messages), before + 2)
        self.assertEqual(messages[-2]["role"], "user")
        self.assertEqual(messages[-2]["content"], "有哪些分类目录？")
        self.assertEqual(messages[-2]["agent_type"], "librarian")
        self.assertEqual(messages[-1]["role"], "assistant")
        self.assertEqual(messages[-1]["agent_type"], "librarian")
        self.assertIn("分类目录分布", messages[-1]["content"])
        session = store.get_session("lib5")
        self.assertIn("最近问答", session["memory_summary"])
        self.assertIn("有哪些分类目录", session["memory_summary"])
        # 再问一次后记忆累积
        await self._ask("哪些书没有匹配到分类？", session_id="lib5")
        memory = store.get_session("lib5")["memory_summary"]
        self.assertIn("最近问答", memory)
        self.assertGreater(len(memory), len(session["memory_summary"]))

    async def test_handle_returns_librarian_response(self):
        root = self.make_books(files=["小王子 - 圣埃克苏佩里.epub"])
        await self._organize(root, session_id="lib6")
        response = await self._orch().handle(AgentRequest(
            message="刚才整理了多少本？", session_id="lib6", user_id="u1",
        ))
        self.assertEqual(response.agent_type, "librarian")
        self.assertEqual(response.agent_display, "图书问答 Agent")
        self.assertEqual(response.execution_mode, "single")
        self.assertIn("最近一次整理汇总", response.content)
        self.assertIsNone(response.error)
        self.assertIsNone(response.pending_confirmation)


if __name__ == "__main__":
    unittest.main()
