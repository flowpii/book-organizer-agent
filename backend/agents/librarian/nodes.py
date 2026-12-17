# -*- coding: utf-8 -*-
"""Librarian Agent 节点：加载上下文 → 问题分类 → 检索报告 → 生成回答 → 保存记忆。"""
from __future__ import annotations

import asyncio
import json
import re
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from langgraph.config import get_stream_writer

from ...core.logger import get_logger
from ...db import store

logger = get_logger(__name__)

_RESULT_LABELS = {
    "moved": "已移动",
    "copied": "已复制",
    "deduplicated": "已去重",
    "skipped": "已跳过",
    "error": "失败",
}

_INTENT_KEYWORDS = (
    ("help", ("帮助", "怎么用", "如何使用", "能做什么", "可以做什么", "功能", "使用说明", "你是谁", "help")),
    ("why", ("为什么", "为啥", "为何", "怎么会", "原因", "怎么分类", "如何分类", "怎么判断", "依据")),
    ("unmatched", ("未匹配", "没匹配", "没有匹配", "未分类", "没分类", "失败", "没找到", "未找到", "无标签")),
    ("categories", ("分类目录", "哪些分类", "什么分类", "分类有哪些", "分类分布", "标签", "分类情况", "类别")),
    ("list_books", ("书单", "明细", "每本书", "有哪些书", "文件列表", "列出", "列表", "处理了哪些")),
    ("interpret", ("解读", "分析", "评价", "总结", "梳理", "汇报")),
    ("history", ("历史", "之前", "以前", "记录", "所有报告", "报告列表", "往期")),
    ("last_summary", ("上次", "最近", "刚才", "上一次", "整理结果", "总结", "汇总", "统计",
                      "多少本", "执行结果", "结果", "报告")),
)


def _now_iso() -> str:
    from datetime import datetime

    return datetime.now().astimezone().isoformat(timespec="seconds")


def _emit(event: Dict[str, Any]) -> None:
    try:
        writer = get_stream_writer()
    except Exception:
        writer = None
    if writer is not None:
        try:
            writer(event)
        except Exception:
            logger.debug("librarian.emit_failed | type=%s", event.get("type"))


def _progress(stage: str, message: str) -> None:
    _emit({"type": "progress", "stage": stage, "message": message})


# ---------------------------------------------------------------------- 节点
def load_context(state: Dict[str, Any]) -> Dict[str, Any]:
    _progress("loading", "正在读取会话记忆与最新整理报告...")
    user_id = str(state.get("user_id") or "local")
    session_id = str(state.get("session_id") or "default")
    message = str(state.get("message") or "").strip()
    memory = ""
    report = None
    recent: List[Dict[str, Any]] = []
    try:
        store.ensure_session(session_id, user_id, title=message[:40] or "图书问答")
        if message and state.get("record_user_message", True):
            store.append_message(session_id, user_id, "user", message, agent_type="librarian")
        session = store.get_session(session_id) or {}
        memory = session.get("memory_summary") or ""
        preferred = state.get("preferred_report_id")
        if preferred:
            report = store.get_report(str(preferred), user_id=user_id)
        if report is None:
            report = store.get_latest_report(session_id=session_id, user_id=user_id)
        recent = store.list_reports(user_id=user_id, limit=8)
    except Exception:
        logger.exception("librarian.load_context_failed")
    return {
        "stage": "loading",
        "memory": memory,
        "report": report,
        "recent_reports": recent,
        "error": None,
    }


def classify_question(state: Dict[str, Any]) -> Dict[str, Any]:
    question = str(state.get("message") or "").strip()
    lowered = question.lower()
    intent = "overview"
    for name, keywords in _INTENT_KEYWORDS:
        if any(k in lowered for k in keywords):
            intent = name
            break
    _progress("routing", "正在分析问题意图...")
    return {"intent": intent, "stage": "classified"}


def route_after_classify(state: Dict[str, Any]) -> str:
    if state.get("intent") == "help":
        return "generate_answer"
    return "retrieve_context"


def retrieve_context(state: Dict[str, Any]) -> Dict[str, Any]:
    intent = str(state.get("intent") or "overview")
    question = str(state.get("message") or "")
    report = state.get("report")
    full = (report or {}).get("report") or {}
    context: Dict[str, Any] = {
        "report": report,
        "full": full,
        "recent": state.get("recent_reports") or [],
    }
    if intent == "why":
        title, item = _extract_book(question, full)
        if item is None and title:
            item = _match_item_by_text(title, full)
        context["book_title"] = title
        context["matched_item"] = item
    _progress("retrieving", "已从整理报告中检索相关信息")
    return {"context": context, "stage": "retrieved"}


def _match_item_by_text(text: str, full: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    needle = text.strip().lower()
    if not needle:
        return None
    for it in full.get("items") or []:
        title = str(it.get("title") or "").lower()
        fname = str(it.get("file") or "").lower()
        stem = Path(str(it.get("file") or "")).stem.lower()
        if needle in title or needle in fname or needle in stem or title in needle or stem in needle:
            return it
    return None


def _extract_book(question: str, full: Dict[str, Any]) -> Tuple[Optional[str], Optional[Dict[str, Any]]]:
    q = str(question or "")
    for pattern in (r"《([^《》]+)》", r"“([^”]+)”", r'"([^"]+)"', r"'([^']+)'"):
        match = re.search(pattern, q)
        if match:
            title = match.group(1).strip()
            return title, _match_item_by_text(title, full)
    items = full.get("items") or []
    ql = q.lower()
    best: Optional[Dict[str, Any]] = None
    best_len = 0
    for it in items:
        candidates = [str(it.get("title") or ""), str(it.get("file") or ""),
                      Path(str(it.get("file") or "")).stem]
        for cand in candidates:
            c = cand.strip().lower()
            if len(c) >= 2 and c in ql and len(c) > best_len:
                best = it
                best_len = len(c)
    if best is not None:
        return str(best.get("title") or best.get("file")), best
    return None, None


# ---------------------------------------------------------------------- 回答构造
HELP_TEXT = """我是图书整理助手，可以帮你：

- **整理本地图书目录**：发送 `整理 <目录路径>`，我会扫描目录中的电子书，到豆瓣匹配图书并按标签分类：在根目录下创建分类目录，单分类移动到对应目录，多标签则复制到每个类别目录（复制完成后删除源文件；也可以设置保留源文件）。
- **回答报告相关问题**：整理完成后，可以继续问：
  - `刚才整理了多少本？` / `总结一下这次整理`
  - `有哪些分类目录？` / `每本书都分到哪里了？`
  - `哪些书没有匹配到分类？`
  - `为什么《书名》分到这些分类？`
  - `查看历史报告`

**常用选项**（可以直接写在消息里）：
- `最多2个分类` / `不限标签数量`
- `保留源文件`（只复制不删除源文件）
- `未匹配的放到未分类`（把未匹配的书归入指定目录）
- `跳过冲突` / `覆盖同名文件`
- `直接执行`（跳过确认，默认执行前会先给出计划并等待你确认）"""


def _no_report_text() -> str:
    return (
        "目前还没有可用的整理报告。\n\n"
        "请先让我整理一个本地图书目录，例如：`整理 D:\\Books`。"
        "整理完成后，我就可以基于报告回答分类、未匹配、执行结果等问题。"
    )


def _answer_help(_state: Dict[str, Any]) -> str:
    return HELP_TEXT


def _answer_last_summary(state: Dict[str, Any], full: Dict[str, Any]) -> str:
    if not full:
        memory = str(state.get("memory") or "").strip()
        if memory:
            return "当前会话还没有保存完整报告，但记忆中有上次整理的摘要：\n\n- %s" % memory
        return _no_report_text()
    summary = full.get("summary") or {}
    lines = [
        "### 最近一次整理汇总",
        "- 目录：`%s`" % full.get("directory", ""),
        "- 报告编号：`%s`（%s）" % (full.get("id", ""), full.get("generated_at", "")),
        "- 共 %d 本图书：已分类 %d 本，未匹配 %d 本，失败 %d 本。" % (
            summary.get("total", 0), summary.get("classified", 0),
            summary.get("unmatched", 0), summary.get("errors", 0)),
        "- 执行结果：移动 %d 本，复制 %d 本，去重 %d 本，跳过 %d 本。" % (
            summary.get("moved", 0), summary.get("copied", 0),
            summary.get("deduplicated", 0), summary.get("skipped", 0)),
    ]
    groups = full.get("categories") or []
    if groups:
        lines.append("- 分类目录：" + "、".join(
            "%s（%d 本）%s" % (g.get("name"), g.get("count", 0), "［未匹配回退］" if g.get("fallback") else "")
            for g in groups))
    warnings = full.get("warnings") or []
    if warnings:
        lines.append("- 注意事项：")
        lines += ["  - %s" % w for w in warnings]
    lines.append("\n你还可以继续问：`哪些书未匹配？`、`每本书的明细`、`为什么《书名》分到这个分类？`")
    return "\n".join(lines)


def _answer_categories(full: Dict[str, Any]) -> str:
    if not full:
        return _no_report_text()
    groups = full.get("categories") or []
    if not groups:
        return "最近的整理没有创建任何分类目录（可能所有图书都未匹配到可用标签）。\n\n可以问 `哪些书未匹配？` 查看详情。"
    lines = ["### 分类目录分布", ""]
    for g in groups:
        tag = "（未匹配回退）" if g.get("fallback") else ""
        lines.append("- **%s**：%d 本%s" % (g.get("name"), g.get("count", 0), tag))
        files = g.get("files") or []
        if files:
            preview = "、".join(files[:8])
            if len(files) > 8:
                preview += " 等 %d 本" % len(files)
            lines.append("  - %s" % preview)
    lines.append("\n共 %d 个分类目录。" % len(groups))
    return "\n".join(lines)


def _answer_unmatched(full: Dict[str, Any]) -> str:
    if not full:
        return _no_report_text()
    items = full.get("items") or []
    targets = [it for it in items if it.get("status") in ("unmatched", "untagged", "error")]
    if not targets:
        return "最近一次整理中所有图书都成功匹配并分类了，没有未匹配或失败的图书。"
    lines = ["### 未匹配 / 失败 / 无可用标签的图书", ""]
    for i, it in enumerate(targets, 1):
        status = it.get("status")
        if status == "error":
            detail = it.get("error") or it.get("message") or "处理失败"
            label = "失败"
        elif status == "untagged":
            detail = it.get("message") or "豆瓣条目没有可用标签"
            label = "无可用标签"
        else:
            detail = it.get("message") or "未在豆瓣找到足够相似的图书"
            label = "未匹配"
        cats = it.get("categories") or []
        extra = " → 已归入「%s」" % " / ".join(cats) if cats else "（保留在根目录）"
        lines.append("%d. **%s** — %s：%s%s" % (i, it.get("file"), label, detail, extra))
    lines.append("\n共 %d 本。" % len(targets))
    return "\n".join(lines)


def _answer_list_books(full: Dict[str, Any]) -> str:
    if not full:
        return _no_report_text()
    items = full.get("items") or []
    if not items:
        return "最近一次整理报告中没有任何图书明细。"
    lines = ["### 逐本明细（共 %d 本）" % len(items), ""]
    for i, it in enumerate(items, 1):
        title = it.get("title") or Path(str(it.get("file") or "")).stem
        cats = it.get("categories") or []
        result = it.get("result")
        if result:
            outcome = _RESULT_LABELS.get(result, result)
        elif cats:
            outcome = "未执行"
        else:
            outcome = "保持不变"
        cat_text = " / ".join(cats) if cats else "无分类"
        if it.get("fallback"):
            cat_text += "（未匹配回退）"
        lines.append("%d. **%s**（`%s`）→ %s；%s" % (i, title, it.get("file"), cat_text, outcome))
        targets = it.get("targets") or []
        if targets:
            lines.append("   - 目标：%s" % "、".join(t.get("dest", "") for t in targets))
    return "\n".join(lines)


def _answer_why(context: Dict[str, Any]) -> str:
    full = context.get("full") or {}
    if not full:
        return _no_report_text()
    item = context.get("matched_item")
    if item is None:
        title = context.get("book_title")
        if title:
            return (
                "没有在最近一次整理报告（`%s`）中找到与「%s」对应的图书。\n\n"
                "请确认书名是否正确，或者先整理包含这本书的目录。" % (full.get("id", ""), title)
            )
        return (
            "请告诉我想了解哪本书，例如：`为什么《活着》分到这些分类？`\n\n"
            "最近一次整理的图书有：%s" % "、".join(
                str(it.get("title") or it.get("file")) for it in (full.get("items") or [])[:12]
            )
        )

    options = full.get("options") or {}
    strategy = options.get("strategy", "smart")
    max_tags = options.get("max_tags", 3)
    lines = ["### 《%s》的分类说明" % (item.get("title") or item.get("file"))]
    lines.append("- 文件：`%s`" % item.get("file"))
    if item.get("subject_id"):
        who = (" / " + item["author"]) if item.get("author") else ""
        year = ("（%s）" % item["year"]) if item.get("year") else ""
        score = item.get("score")
        score_text = ("，匹配置信度 %.2f" % float(score)) if score is not None else ""
        lines.append("- 豆瓣匹配：《%s》%s%s，条目 ID %s%s" % (
            item.get("title"), who, year, item.get("subject_id"), score_text))
    else:
        lines.append("- 豆瓣匹配：未匹配到足够相似的图书（%s）" % (item.get("message") or "无结果"))

    tags = item.get("tags") or []
    lines.append("- 豆瓣标签：%s" % (" / ".join(tags) if tags else "（无标签）"))
    cats = item.get("categories") or []
    if item.get("fallback"):
        lines.append("- 分类结果：未匹配到可用分类，按回退设置归入「%s」。" % " / ".join(cats))
    elif item.get("status") == "classified":
        lines.append("- 分类结果：%s" % (" / ".join(cats) if cats else "（无）"))
        order = "按豆瓣标签原顺序取前 %s 个" % max_tags if strategy == "top" else "优先选择像分类的标签"
        lines.append("- 选择依据：从豆瓣标签中按 **%s** 策略筛选（%s，最多 %s 个），并过滤书名、作者、出版社等噪声标签。" % (
            strategy, order, "不限" if not max_tags else max_tags))
        if len(cats) > 1:
            lines.append("- 多分类处理：复制到每个类别目录后删除源文件（若开启保留源文件则不删除）。")
    elif item.get("status") == "untagged":
        lines.append("- 分类结果：豆瓣条目有标签但没有可用作分类的标签，保持不变。")
    else:
        lines.append("- 分类结果：未匹配到豆瓣分类，保持不变。")

    targets = item.get("targets") or []
    if targets:
        lines.append("- 目标位置：")
        for t in targets:
            lines.append("  - %s → `%s`" % (t.get("action"), t.get("dest")))
    if item.get("result"):
        lines.append("- 执行结果：%s（%s）" % (
            _RESULT_LABELS.get(item["result"], item["result"]), item.get("result_message") or ""))
    elif item.get("status") == "error":
        lines.append("- 失败原因：%s" % (item.get("error") or item.get("message")))
    return "\n".join(lines)


def _answer_history(recent: List[Dict[str, Any]]) -> str:
    if not recent:
        return "还没有历史整理报告。发送 `整理 <目录路径>` 开始第一次整理吧。"
    lines = ["### 最近的历史报告", ""]
    for i, rep in enumerate(recent, 1):
        summary = rep.get("summary") or {}
        lines.append("%d. `%s` — %s（%s）" % (
            i, rep.get("id"), rep.get("directory") or "（未知目录）", rep.get("created_at") or ""))
        lines.append("   - 共 %d 本：移动 %d，复制 %d，去重 %d，未匹配 %d，失败 %d；状态 %s" % (
            summary.get("total", 0), summary.get("moved", 0), summary.get("copied", 0),
            summary.get("deduplicated", 0), summary.get("unmatched", 0),
            summary.get("errors", 0), rep.get("status", "")))
    lines.append("\n在「整理报告」页面可以查看每份报告的完整明细。")
    return "\n".join(lines)


def _answer_interpret(full: Dict[str, Any]) -> str:
    """对一次整理结果做结构化解读（流水线「整理并解读」与「总结」类问题共用）。"""
    if not full:
        return _no_report_text()
    summary = full.get("summary") or {}
    items = full.get("items") or []
    groups = list(full.get("categories") or [])
    total = int(summary.get("total", 0) or 0)
    classified = int(summary.get("classified", 0) or 0)
    pct = ("%.0f%%" % (100.0 * classified / total)) if total else "0%"
    lines = [
        "### 本次整理解读",
        "",
        "**整体情况**：目录 `%s` 共 %d 本图书，已分类 %d 本（%s），未匹配 %d 本，失败 %d 本；"
        "执行结果为移动 %d 本、复制 %d 本、去重 %d 本、跳过 %d 本。" % (
            full.get("directory", ""), total, classified, pct,
            int(summary.get("unmatched", 0) or 0), int(summary.get("errors", 0) or 0),
            int(summary.get("moved", 0) or 0), int(summary.get("copied", 0) or 0),
            int(summary.get("deduplicated", 0) or 0), int(summary.get("skipped", 0) or 0)),
    ]

    if groups:
        ordered = sorted(groups, key=lambda g: (-int(g.get("count", 0) or 0), g.get("name", "")))
        lines += ["", "**分类分布**："]
        for g in ordered:
            tag = "（未匹配回退）" if g.get("fallback") else ""
            lines.append("- %s：%d 本%s" % (g.get("name"), int(g.get("count", 0) or 0), tag))
        top = ordered[0]
        lines.append(
            "- 占比最高的分类是「%s」（%d 本），共创建 %d 个分类目录。"
            % (top.get("name"), int(top.get("count", 0) or 0), len(groups))
        )

    multi = [it for it in items if len(it.get("categories") or []) > 1]
    if multi:
        lines += ["", "**多标签图书（%d 本）**：已复制到每个类别目录：" % len(multi)]
        for it in multi[:12]:
            lines.append("- 《%s》→ %s" % (
                it.get("title") or it.get("file"), " / ".join(it.get("categories") or [])))
        if len(multi) > 12:
            lines.append("- … 其余 %d 本见报告明细" % (len(multi) - 12))

    fallback_items = [it for it in items if it.get("fallback")]
    if fallback_items:
        folder = fallback_items[0].get("categories") or ["未分类"]
        lines += ["", "**未匹配回退（%d 本）**：已归入「%s」：" % (len(fallback_items), " / ".join(folder))]
        for it in fallback_items[:10]:
            lines.append("- %s（%s）" % (it.get("file"), it.get("message") or "未匹配"))
        if len(fallback_items) > 10:
            lines.append("- … 其余 %d 本见报告明细" % (len(fallback_items) - 10))
    else:
        untouched = [it for it in items if not it.get("categories")]
        if untouched:
            lines += ["", "**未处理（%d 本）**：未匹配或失败，保留在根目录：" % len(untouched)]
            for it in untouched[:10]:
                detail = it.get("error") or it.get("message") or it.get("reason") or ""
                lines.append("- %s%s" % (it.get("file"), ("（%s）" % detail) if detail else ""))
            if len(untouched) > 10:
                lines.append("- … 其余 %d 本见报告明细" % (len(untouched) - 10))

    warnings = full.get("warnings") or []
    if warnings:
        lines += ["", "**注意事项**："] + ["- %s" % w for w in warnings]

    suggestions: List[str] = []
    if any(not it.get("categories") for it in items) and not fallback_items:
        suggestions.append("有图书未匹配到分类；可设置回退目录（例如说「未匹配的放到未分类」）后重新整理。")
    if int(summary.get("errors", 0) or 0) > 0:
        suggestions.append("存在失败项，可检查文件名、网络或调大重试次数后重试。")
    if multi:
        suggestions.append("多标签图书已在每个类别目录各保留一份，删除任意一份不会影响其他分类目录。")
    if not suggestions:
        suggestions.append("分类结果已写入报告，可在「整理报告」页面查看逐本明细。")
    lines += ["", "**建议**："] + ["- %s" % s for s in suggestions]
    return "\n".join(lines)


def _answer_overview(state: Dict[str, Any], full: Dict[str, Any]) -> str:
    question = str(state.get("message") or "").strip()
    if not question:
        return HELP_TEXT
    if full:
        summary = full.get("summary") or {}
        groups = full.get("categories") or []
        lines = [
            "### 图书整理助手",
            "最近一次整理的目录是 `%s`（报告 `%s`）：共 %d 本，已分类 %d 本，未匹配 %d 本，移动 %d 本，复制 %d 本。" % (
                full.get("directory", ""), full.get("id", ""), summary.get("total", 0),
                summary.get("classified", 0), summary.get("unmatched", 0),
                summary.get("moved", 0), summary.get("copied", 0)),
        ]
        if groups:
            lines.append("分类目录：" + "、".join(
                "%s（%d）" % (g.get("name"), g.get("count", 0)) for g in groups))
        lines.append("\n你可以这样问我：")
        lines.append("- `刚才整理了多少本？`")
        lines.append("- `哪些书没有匹配到分类？`")
        lines.append("- `为什么《书名》分到这个分类？`")
        lines.append("- `列出每本书的明细` / `查看历史报告`")
        lines.append("\n也可以直接发送 `整理 <目录路径>` 开始新的整理。")
        return "\n".join(lines)
    return HELP_TEXT


def _compact_facts(full: Dict[str, Any]) -> str:
    if not full:
        return ""
    tiny = {
        "id": full.get("id"),
        "directory": full.get("directory"),
        "status": full.get("status"),
        "summary": full.get("summary"),
        "categories": [
            {"name": g.get("name"), "count": g.get("count"), "fallback": g.get("fallback")}
            for g in (full.get("categories") or [])
        ],
        "warnings": full.get("warnings"),
        "options": full.get("options"),
        "items": [
            {
                "file": it.get("file"), "title": it.get("title"), "status": it.get("status"),
                "tags": it.get("tags"), "categories": it.get("categories"),
                "fallback": it.get("fallback"), "mode": it.get("mode"),
                "result": it.get("result"), "message": it.get("message"),
                "targets": [t.get("dest") for t in (it.get("targets") or [])],
            }
            for it in (full.get("items") or [])[:40]
        ],
    }
    return json.dumps(tiny, ensure_ascii=False)[:6000]


async def _maybe_polish(question: str, draft: str, full: Dict[str, Any]) -> str:
    try:
        from ...core.llm_factory import llm_complete, llm_enabled

        if not llm_enabled() or not draft:
            return draft
        system = (
            "你是图书整理助手 Librarian。只能依据给定的整理报告事实回答用户问题，"
            "不要编造数据；使用简洁的中文 Markdown。"
        )
        user = (
            "用户问题：%s\n\n参考回答草稿：\n%s\n\n整理报告数据：\n%s"
            % (question, draft, _compact_facts(full))
        )
        text = await llm_complete(system, user)
        text = (text or "").strip()
        return text or draft
    except Exception:
        logger.debug("librarian.llm_polish_failed")
        return draft


def _compose_answer(state: Dict[str, Any], context: Dict[str, Any]) -> str:
    intent = str(state.get("intent") or "overview")
    full = context.get("full") or {}
    if intent == "help":
        return HELP_TEXT
    if intent == "why":
        return _answer_why(context)
    if intent == "unmatched":
        return _answer_unmatched(full)
    if intent == "categories":
        return _answer_categories(full)
    if intent == "list_books":
        return _answer_list_books(full)
    if intent == "interpret":
        return _answer_interpret(full)
    if intent == "history":
        return _answer_history(context.get("recent") or [])
    if intent == "last_summary":
        return _answer_last_summary(state, full)
    return _answer_overview(state, full)


def _emit_tokens(answer: str) -> None:
    text = str(answer or "")
    if not text:
        return
    buf: List[str] = []
    size = 0
    for ch in text:
        buf.append(ch)
        size += 1
        if ch == "\n" or size >= 48:
            _emit({"type": "token", "content": "".join(buf)})
            buf = []
            size = 0
    if buf:
        _emit({"type": "token", "content": "".join(buf)})


async def generate_answer(state: Dict[str, Any]) -> Dict[str, Any]:
    context = state.get("context") or {}
    if not context:
        full = (state.get("report") or {}).get("report") or {}
        context = {"report": state.get("report"), "full": full,
                   "recent": state.get("recent_reports") or []}
    _progress("answering", "正在生成回答...")
    draft = _compose_answer(state, context)
    answer = await _maybe_polish(str(state.get("message") or ""), draft, context.get("full") or {})
    _emit_tokens(answer)
    await asyncio.sleep(0)
    return {"answer": answer, "response": answer, "stage": "answered"}


def save_memory(state: Dict[str, Any]) -> Dict[str, Any]:
    user_id = str(state.get("user_id") or "local")
    session_id = str(state.get("session_id") or "default")
    answer = str(state.get("answer") or state.get("response") or "").strip()
    question = str(state.get("message") or "").strip()
    try:
        store.ensure_session(session_id, user_id)
        if answer:
            store.append_message(session_id, user_id, "assistant", answer, agent_type="librarian")
        base = str(state.get("memory") or "").strip()
        if question or answer:
            snippet = "最近问答：问「%s」→ %s" % (
                question[:80], answer.replace("\n", " ")[:200]
            )
            summary = (base + "\n" + snippet).strip() if base else snippet
            store.update_session_memory(session_id, summary[:2000])
    except Exception:
        logger.exception("librarian.save_memory_failed")
    return {"stage": "saved"}
