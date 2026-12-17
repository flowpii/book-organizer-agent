# -*- coding: utf-8 -*-
"""Organizer Agent 测试：计划生成、HitL 确认/取消、执行、冲突与选项、报告与记忆。"""
from __future__ import annotations

import json
import unittest
from pathlib import Path

from backend.config import get_settings
from backend.core.orchestrator import get_orchestrator
from backend.db import store
from tests.helpers import (
    AsyncTempTestCase,
    FakeDoubanClient,
    collect_events,
    events_of,
)


class OrganizerAgentTests(AsyncTempTestCase):
    async def _organize(self, directory, *, session_id="s1", user_id="u1",
                        options=None, auto_confirm=None, message=""):
        orch = get_orchestrator()
        return await collect_events(orch.stream_organize(
            user_id=user_id, session_id=session_id, directory=str(directory),
            message=message, options=options or {}, auto_confirm=auto_confirm,
        ))

    async def _confirm(self, *, session_id="s1", user_id="u1", action="confirm"):
        orch = get_orchestrator()
        return await collect_events(orch.stream_confirm(
            user_id=user_id, session_id=session_id, action=action,
        ))

    async def test_plan_interrupt_then_confirm_executes(self):
        root = self.make_books()
        events = await self._organize(root, auto_confirm=False)

        routing = events_of(events, "routing_decision")[0]
        self.assertEqual(routing["agent_type"], "organizer")
        self.assertEqual(routing["execution_mode"], "single")
        self.assertEqual(events_of(events, "item"), [
            e for e in events if e.get("type") == "item"
        ])
        self.assertEqual(len(events_of(events, "item")), 4)

        plans = events_of(events, "plan")
        self.assertEqual(len(plans), 1)
        plan = plans[0]["plan"]
        self.assertEqual(plan["total"], 4)
        self.assertEqual(plan["classified"], 3)
        self.assertEqual(plan["unmatched"], 1)
        self.assertEqual(plan["errors"], 0)
        self.assertEqual(
            plan["actions_preview"],
            {"move": 1, "copy": 2, "dedupe": 0, "skip": 0, "untouched": 1, "targets": 6},
        )
        self.assertTrue(plan["can_execute"])
        category_names = {g["name"] for g in plan["categories"]}
        self.assertEqual(category_names, {"小说", "中国文学", "当代文学", "科幻", "童话"})
        self.assertTrue(plan["plan_text"].startswith("### 图书整理计划"))
        self.assertIn("等待你确认", " ".join(e["message"] for e in events_of(events, "progress")))

        by_file = {it["file"]: it for it in plan["items"]}
        huozhe = by_file["活着 - 余华.epub"]
        self.assertEqual(huozhe["status"], "classified")
        self.assertEqual(huozhe["categories"], ["小说", "中国文学", "当代文学"])
        self.assertEqual(huozhe["mode"], "copy")
        self.assertTrue(huozhe["feasible"])
        self.assertEqual([t["dest"] for t in huozhe["targets"]], [
            "小说/活着 - 余华.epub", "中国文学/活着 - 余华.epub", "当代文学/活着 - 余华.epub",
        ])
        self.assertEqual(huozhe["subject_id"], "1001")
        self.assertEqual(huozhe["title"], "活着")
        self.assertIn("小说", huozhe["tags"])

        santi = by_file["三体 - 刘慈欣.epub"]
        self.assertEqual(santi["categories"], ["科幻", "小说"])
        self.assertEqual(santi["mode"], "copy")

        prince = by_file["小王子 - 圣埃克苏佩里.epub"]
        self.assertEqual(prince["categories"], ["童话"])
        self.assertEqual(prince["mode"], "move")

        missing = by_file["不存在的书 - 无名.pdf"]
        self.assertEqual(missing["status"], "unmatched")
        self.assertFalse(missing["feasible"])
        self.assertEqual(missing["categories"], [])
        self.assertEqual(missing["mode"], "none")

        interrupts = events_of(events, "interrupt")
        self.assertEqual(len(interrupts), 1)
        interrupt = interrupts[0]
        self.assertEqual(interrupt["kind"], "plan_confirmation")
        self.assertIn("即将整理目录", interrupt["prompt"])
        self.assertEqual(interrupt["directory"], plan["directory"])
        self.assertIsNotNone(interrupt["plan"])
        self.assertEqual(interrupt["plan"]["total"], 4)

        meta = events_of(events, "meta")[-1]
        self.assertTrue(meta["pending_confirmation"])
        self.assertEqual(meta["confirmation"]["kind"], "plan_confirmation")
        done = events_of(events, "done")[-1]
        self.assertTrue(done["interrupted"])

        # 确认前不修改文件系统、不写报告
        for name in ("活着 - 余华.epub", "三体 - 刘慈欣.epub",
                     "小王子 - 圣埃克苏佩里.epub", "不存在的书 - 无名.pdf"):
            self.assertTrue((root / name).is_file(), name)
        self.assertFalse((root / "小说").exists())
        self.assertEqual(store.list_reports(user_id="u1"), [])
        pending = await get_orchestrator().get_pending_confirmation("u1", "s1")
        self.assertIsNotNone(pending)
        self.assertIn("即将整理目录", pending["prompt"])
        self.assertEqual(pending["plan"]["total"], 4)

        # 确认 → 执行
        confirm_events = await self._confirm(action="confirm")
        self.assertEqual(events_of(confirm_events, "progress")[0]["stage"], "confirmed")
        results = events_of(confirm_events, "item_result")
        self.assertEqual(len(results), 3)
        reports = events_of(confirm_events, "report")
        self.assertEqual(len(reports), 1)
        report = reports[0]["report"]
        self.assertEqual(report["status"], "executed")
        self.assertTrue(report["executed"])
        self.assertTrue(report["id"].startswith("rep_"))
        summary = report["summary"]
        self.assertEqual(summary["total"], 4)
        self.assertEqual(summary["classified"], 3)
        self.assertEqual(summary["unmatched"], 1)
        self.assertEqual(summary["moved"], 1)
        self.assertEqual(summary["copied"], 2)
        self.assertEqual(summary["deduplicated"], 0)
        self.assertEqual(summary["skipped"], 0)
        self.assertEqual(summary["errors"], 0)

        tokens = "".join(e["content"] for e in events_of(confirm_events, "token"))
        self.assertIn("整理完成", tokens)
        self.assertIn(report["id"], tokens)
        meta2 = events_of(confirm_events, "meta")[-1]
        self.assertFalse(meta2["pending_confirmation"])
        self.assertEqual(meta2["report_id"], report["id"])
        done2 = events_of(confirm_events, "done")[-1]
        self.assertFalse(done2["interrupted"])
        self.assertEqual(done2["report_id"], report["id"])

        # 文件系统结果：多分类复制后删除源文件，单分类移动，未匹配留在根目录
        self.assertFalse((root / "活着 - 余华.epub").exists())
        for cat in ("小说", "中国文学", "当代文学"):
            self.assertTrue((root / cat / "活着 - 余华.epub").is_file(), cat)
        self.assertFalse((root / "三体 - 刘慈欣.epub").exists())
        for cat in ("科幻", "小说"):
            self.assertTrue((root / cat / "三体 - 刘慈欣.epub").is_file(), cat)
        self.assertFalse((root / "小王子 - 圣埃克苏佩里.epub").exists())
        self.assertTrue((root / "童话" / "小王子 - 圣埃克苏佩里.epub").is_file())
        self.assertTrue((root / "不存在的书 - 无名.pdf").is_file())
        dirs = {p.name for p in root.iterdir() if p.is_dir()}
        self.assertEqual(dirs, {"小说", "中国文学", "当代文学", "科幻", "童话"})

        # 报告、消息、记忆、报告文件
        reports_list = store.list_reports(user_id="u1")
        self.assertEqual(len(reports_list), 1)
        self.assertEqual(reports_list[0]["id"], report["id"])
        detail = store.get_report(report["id"], user_id="u1")
        self.assertIn("# 图书整理报告", detail["markdown"])
        self.assertEqual(detail["report"]["summary"]["total"], 4)
        report_file = get_settings().reports_dir / ("%s.json" % report["id"])
        self.assertTrue(report_file.is_file())
        saved = json.loads(report_file.read_text(encoding="utf-8"))
        self.assertEqual(saved["id"], report["id"])

        session = store.get_session("s1")
        self.assertEqual(session["last_report_id"], report["id"])
        self.assertIn("最近一次整理", session["memory_summary"])
        messages = store.get_messages("s1")
        self.assertEqual([m["role"] for m in messages], ["user", "assistant"])
        self.assertEqual(messages[0]["agent_type"], "organizer")
        self.assertIn("整理完成", messages[1]["content"])

        # 已无待确认计划
        self.assertIsNone(await get_orchestrator().get_pending_confirmation("u1", "s1"))
        again = await self._confirm(action="confirm")
        self.assertTrue(events_of(again, "error"))
        self.assertIn("没有待确认", events_of(again, "error")[0]["message"])

    async def test_cancel_keeps_files_and_saves_no_report(self):
        root = self.make_books()
        await self._organize(root, auto_confirm=False)
        events = await self._confirm(action="cancel")
        tokens = "".join(e["content"] for e in events_of(events, "token"))
        self.assertIn("已取消整理", tokens)
        self.assertIn("未修改任何文件", tokens)
        self.assertFalse(events_of(events, "report"))
        self.assertFalse(events_of(events, "item_result"))
        for name in ("活着 - 余华.epub", "三体 - 刘慈欣.epub",
                     "小王子 - 圣埃克苏佩里.epub", "不存在的书 - 无名.pdf"):
            self.assertTrue((root / name).is_file(), name)
        dirs = [p for p in root.iterdir() if p.is_dir()]
        self.assertEqual(dirs, [])
        self.assertEqual(store.list_reports(user_id="u1"), [])
        self.assertIsNone(await get_orchestrator().get_pending_confirmation("u1", "s1"))
        messages = store.get_messages("s1")
        self.assertEqual(messages[-1]["role"], "assistant")
        self.assertIn("已取消", messages[-1]["content"])

    async def test_auto_confirm_with_max_tags_and_unmatched_dir(self):
        root = self.make_books()
        events = await self._organize(
            root, auto_confirm=True,
            options={"max_tags": 2, "unmatched_dir": "未分类"},
        )
        self.assertFalse(events_of(events, "interrupt"))
        plan = events_of(events, "plan")[0]["plan"]
        by_file = {it["file"]: it for it in plan["items"]}
        self.assertEqual(by_file["活着 - 余华.epub"]["categories"], ["小说", "中国文学"])
        self.assertEqual(by_file["三体 - 刘慈欣.epub"]["categories"], ["科幻", "小说"])
        unmatched = by_file["不存在的书 - 无名.pdf"]
        self.assertTrue(unmatched["fallback"])
        self.assertEqual(unmatched["categories"], ["未分类"])
        self.assertEqual(unmatched["mode"], "move")
        self.assertEqual(plan["actions_preview"]["move"], 2)
        self.assertEqual(plan["actions_preview"]["copy"], 2)
        self.assertEqual(plan["actions_preview"]["untouched"], 0)

        report = events_of(events, "report")[0]["report"]
        self.assertEqual(report["summary"]["moved"], 2)
        self.assertEqual(report["summary"]["copied"], 2)
        self.assertEqual(report["summary"]["unmatched"], 1)
        self.assertFalse((root / "活着 - 余华.epub").exists())
        self.assertTrue((root / "小说/活着 - 余华.epub").is_file())
        self.assertFalse((root / "当代文学").exists())
        self.assertFalse((root / "不存在的书 - 无名.pdf").exists())
        self.assertTrue((root / "未分类/不存在的书 - 无名.pdf").is_file())
        fallback_group = [g for g in report["categories"] if g["name"] == "未分类"][0]
        self.assertTrue(fallback_group["fallback"])

    async def test_keep_source_and_top_strategy(self):
        root = self.make_books(files=["活着 - 余华.epub", "不存在的书 - 无名.pdf"])
        events = await self._organize(
            root, auto_confirm=True,
            options={"strategy": "top", "max_tags": 1, "keep_source": True},
        )
        plan = events_of(events, "plan")[0]["plan"]
        by_file = {it["file"]: it for it in plan["items"]}
        self.assertEqual(by_file["活着 - 余华.epub"]["categories"], ["小说"])
        self.assertEqual(by_file["活着 - 余华.epub"]["mode"], "copy")
        self.assertIn("保留源文件", " ".join(plan["warnings"]))
        report = events_of(events, "report")[0]["report"]
        self.assertEqual(report["summary"]["copied"], 1)
        self.assertEqual(report["summary"]["moved"], 0)
        self.assertTrue((root / "活着 - 余华.epub").is_file())
        self.assertTrue((root / "小说/活着 - 余华.epub").is_file())
        self.assertTrue((root / "不存在的书 - 无名.pdf").is_file())

    async def test_conflict_rename(self):
        root = self.make_books(files=["小王子 - 圣埃克苏佩里.epub"])
        target_dir = root / "童话"
        target_dir.mkdir()
        old = target_dir / "小王子 - 圣埃克苏佩里.epub"
        old.write_bytes(b"old content")
        events = await self._organize(root, auto_confirm=True)
        plan = events_of(events, "plan")[0]["plan"]
        self.assertEqual(plan["items"][0]["mode"], "move")
        self.assertEqual(plan["items"][0]["targets"][0]["mode"], "rename")
        self.assertIn("自动重命名", " ".join(plan["warnings"]))
        report = events_of(events, "report")[0]["report"]
        self.assertEqual(report["summary"]["moved"], 1)
        self.assertEqual(old.read_bytes(), b"old content")
        renamed = target_dir / "小王子 - 圣埃克苏佩里 (1).epub"
        self.assertTrue(renamed.is_file())
        self.assertFalse((root / "小王子 - 圣埃克苏佩里.epub").exists())

    async def test_conflict_skip_results_in_no_action(self):
        root = self.make_books(files=["小王子 - 圣埃克苏佩里.epub"])
        target_dir = root / "童话"
        target_dir.mkdir()
        old = target_dir / "小王子 - 圣埃克苏佩里.epub"
        old.write_bytes(b"old content")
        events = await self._organize(
            root, auto_confirm=True, options={"on_conflict": "skip"},
        )
        plan = events_of(events, "plan")[0]["plan"]
        self.assertFalse(plan["can_execute"])
        self.assertFalse(plan["items"][0]["feasible"])
        self.assertEqual(plan["items"][0]["mode"], "skip")
        self.assertTrue(any("被跳过" in w for w in plan["warnings"]))
        self.assertFalse(events_of(events, "report"))
        tokens = "".join(e["content"] for e in events_of(events, "token"))
        self.assertIn("没有可执行的文件操作", tokens)
        self.assertTrue((root / "小王子 - 圣埃克苏佩里.epub").is_file())
        self.assertEqual(old.read_bytes(), b"old content")

    async def test_single_file_error_isolated(self):
        self.fake = FakeDoubanClient(fail_queries=["坏网络"])
        root = self.make_books(files=["坏网络.epub", "小王子 - 圣埃克苏佩里.epub"])
        events = await self._organize(root, auto_confirm=True)
        plan = events_of(events, "plan")[0]["plan"]
        by_file = {it["file"]: it for it in plan["items"]}
        bad = by_file["坏网络.epub"]
        self.assertEqual(bad["status"], "error")
        self.assertIn("模拟网络错误", bad["error"])
        self.assertFalse(bad["feasible"])
        self.assertEqual(by_file["小王子 - 圣埃克苏佩里.epub"]["status"], "classified")
        report = events_of(events, "report")[0]["report"]
        self.assertEqual(report["summary"]["errors"], 1)
        self.assertEqual(report["summary"]["moved"], 1)
        self.assertTrue((root / "坏网络.epub").is_file())
        self.assertTrue((root / "童话/小王子 - 圣埃克苏佩里.epub").is_file())

    async def test_empty_and_invalid_directories(self):
        empty = self.tmp / "empty"
        empty.mkdir()
        (empty / "note.md").write_text("not a book", encoding="utf-8")
        events = await self._organize(empty, auto_confirm=True)
        tokens = "".join(e["content"] for e in events_of(events, "token"))
        self.assertIn("没有可处理的图书文件", tokens)
        self.assertFalse(events_of(events, "report"))
        self.assertTrue(events_of(events, "done")[-1]["session_id"])

        missing_events = await self._organize(self.tmp / "missing_dir", auto_confirm=True)
        tokens2 = "".join(e["content"] for e in events_of(missing_events, "token"))
        self.assertIn("整理未能完成", tokens2)
        self.assertIn("目录不存在", tokens2)
        self.assertFalse(events_of(missing_events, "report"))

        a_file = self.tmp / "plain.txt"
        a_file.write_text("x", encoding="utf-8")
        file_events = await self._organize(a_file, auto_confirm=True)
        tokens3 = "".join(e["content"] for e in events_of(file_events, "token"))
        self.assertIn("路径不是目录", tokens3)

    async def test_user_message_and_title_saved(self):
        root = self.make_books(files=["小王子 - 圣埃克苏佩里.epub"])
        await self._organize(root, auto_confirm=True, message="帮我整理这个目录", session_id="msg1")
        messages = store.get_messages("msg1")
        self.assertEqual(messages[0]["role"], "user")
        self.assertEqual(messages[0]["content"], "帮我整理这个目录")
        session = store.get_session("msg1")
        self.assertEqual(session["title"], str(root.resolve())[:40])
        self.assertEqual(session["user_id"], "u1")

    async def test_new_request_overrides_pending_interrupt(self):
        root = self.make_books(files=["小王子 - 圣埃克苏佩里.epub"])
        first = await self._organize(root, auto_confirm=False)
        self.assertTrue(events_of(first, "interrupt"))
        second = await self._organize(root, auto_confirm=True)
        self.assertFalse(events_of(second, "interrupt"))
        self.assertTrue(events_of(second, "report"))
        self.assertIsNone(await get_orchestrator().get_pending_confirmation("u1", "s1"))
        self.assertFalse((root / "小王子 - 圣埃克苏佩里.epub").exists())
        self.assertTrue((root / "童话/小王子 - 圣埃克苏佩里.epub").is_file())

    async def test_isbn_only_file_matches(self):
        root = self.make_books(files=["9787536692930.epub"])
        events = await self._organize(root, auto_confirm=True)
        plan = events_of(events, "plan")[0]["plan"]
        item = plan["items"][0]
        self.assertEqual(item["status"], "classified")
        self.assertEqual(item["subject_id"], "1002")
        self.assertEqual(item["categories"], ["科幻", "小说"])
        self.assertTrue((root / "科幻/9787536692930.epub").is_file())


if __name__ == "__main__":
    unittest.main()
