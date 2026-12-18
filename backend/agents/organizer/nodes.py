# -*- coding: utf-8 -*-
"""Organizer Agent 各节点：加载上下文 → 扫描 → 豆瓣分类 → 评估 → 计划 → HitL 确认 → 执行 → 报告 → 保存。

节点通过 SSE 自定义事件（get_stream_writer）实时推送 progress / item / plan / item_result / report，
通过 langgraph.types.interrupt 实现执行前的人工确认（Human-in-the-Loop）。
"""
from __future__ import annotations

import asyncio
import json
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

from langgraph.config import get_stream_writer
from langgraph.types import interrupt

from ...classification import batch_initial_judgments, classify_book
from ...classification.models import ClassificationOutcome
from ...config import get_settings
from ...core.llm_factory import llm_enabled
from ...core.logger import get_logger
from ...db import store
from ...mcp import McpDoubanClient, get_tool_client
from ...mcp.douban_server import build_douban_service, use_douban_service
from .options import normalize_options, public_options

logger = get_logger(__name__)

_CONFIRM_WORDS = {
    "confirm", "approve", "approved", "yes", "y", "ok", "okay", "true",
    "accept", "continue", "执行", "确认", "同意", "是", "好的", "继续",
}

_MODE_LABELS = {"move": "移动", "copy": "复制", "dedupe": "去重", "skip": "跳过", "none": "不变"}
_RESULT_LABELS = {
    "moved": "已移动",
    "copied": "已复制",
    "deduplicated": "已去重",
    "skipped": "已跳过",
    "error": "失败",
}


# ---------------------------------------------------------------------- 通用工具
def _now_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def _emit(event: Dict[str, Any]) -> None:
    """向 SSE 流写出一条自定义事件；不在流式上下文中时静默忽略。"""
    try:
        writer = get_stream_writer()
    except Exception:
        writer = None
    if writer is not None:
        try:
            writer(event)
        except Exception:
            logger.debug("organizer.emit_failed | type=%s", event.get("type"))


def _progress(stage: str, message: str, **extra: Any) -> None:
    payload = {"type": "progress", "stage": stage, "message": message}
    payload.update(extra)
    _emit(payload)


def _parse_confirmation(payload: Any) -> bool:
    if isinstance(payload, bool):
        return payload
    if isinstance(payload, dict):
        for key in ("action", "decision", "confirmed", "confirm", "answer"):
            if key in payload:
                return _parse_confirmation(payload[key])
        return False
    if isinstance(payload, str):
        return payload.strip().lower() in _CONFIRM_WORDS
    return False


def _build_item(
    filename: str,
    parsed: Any,
    classification: Any,
    categories: List[str],
    fallback: bool,
    plan_info: Optional[Dict[str, Any]],
    item_status: str,
    error_text: Optional[str],
    message: str,
) -> Dict[str, Any]:
    match = getattr(classification, "match", None)
    title = parsed.title or parsed.clean_stem or Path(filename).stem or filename
    author = parsed.author or ""
    year = ""
    subject_id = ""
    url = ""
    score = None
    if match is not None:
        suggestion = match.suggestion
        title = suggestion.title or title
        author = suggestion.author or author
        year = suggestion.year or ""
        subject_id = suggestion.subject_id or ""
        url = suggestion.url or (
            "https://book.douban.com/subject/%s/" % subject_id if subject_id else ""
        )
        try:
            score = round(float(match.score), 4)
        except (TypeError, ValueError):
            score = None

    feasible = False
    mode = "none"
    reason = ""
    targets: List[Dict[str, Any]] = []
    cats = list(categories or [])
    is_fallback = bool(fallback)
    if plan_info:
        cats = list(plan_info.get("categories") or cats)
        is_fallback = bool(plan_info.get("fallback", is_fallback))
        feasible = bool(plan_info.get("feasible", False))
        mode = str(plan_info.get("mode") or "none")
        reason = str(plan_info.get("reason") or "")
        targets = list(plan_info.get("targets") or [])
    elif not cats:
        if item_status in ("unmatched", "untagged"):
            reason = "未匹配到豆瓣分类"
        elif item_status == "error":
            reason = error_text or message or "处理失败"

    return {
        "file": filename,
        "status": item_status,
        "title": title,
        "author": author,
        "year": year,
        "subject_id": subject_id,
        "url": url,
        "score": score,
        "tags": list(getattr(classification, "tags", []) or []),
        "categories": cats,
        "low_confidence": bool(getattr(classification, "low_confidence", False)),
        "confidence": str(getattr(classification, "confidence", "high") or "high"),
        "book_type": str(getattr(classification, "book_type", "") or ""),
        "evidence_chain": list(getattr(classification, "evidence_chain", []) or []),
        "rules": list(getattr(classification, "rules", []) or []),
        "fallback": is_fallback,
        "mode": mode,
        "feasible": feasible,
        "reason": reason,
        "targets": targets,
        "message": message or "",
        "error": error_text,
        "execution": None,
        "result": None,
        "result_message": "",
    }


def _classify_counts(items: List[Dict[str, Any]]) -> Dict[str, int]:
    return {
        "classified": sum(1 for it in items if it.get("status") == "classified"),
        "unmatched": sum(1 for it in items if it.get("status") in ("unmatched", "untagged")),
        "errors": sum(1 for it in items if it.get("status") == "error"),
    }


def _summary_text(total: int, classified: int, unmatched: int, errors: int,
                  actions: Dict[str, int]) -> str:
    return (
        "共 %d 本图书：已分类 %d 本，未匹配 %d 本，失败 %d 本；"
        "计划移动 %d 本、复制 %d 本、去重 %d 本、跳过 %d 本，保持不变 %d 本。"
        % (
            total, classified, unmatched, errors,
            actions.get("move", 0), actions.get("copy", 0),
            actions.get("dedupe", 0), actions.get("skip", 0),
            actions.get("untouched", 0),
        )
    )


def _plan_text(plan: Dict[str, Any]) -> str:
    lines = [
        "### 图书整理计划",
        "- 目录：`%s`" % plan.get("directory", ""),
        "- %s" % plan.get("summary_text", ""),
        "",
        "#### 分类目录分布",
    ]
    groups = plan.get("categories") or []
    if groups:
        for g in groups:
            tag = "（未匹配回退）" if g.get("fallback") else ""
            lines.append("- **%s**：%d 本%s" % (g.get("name"), g.get("count", 0), tag))
    else:
        lines.append("- （无）")

    items = plan.get("items") or []
    lines += ["", "#### 逐本明细"]
    for i, it in enumerate(items[:40], 1):
        if it.get("feasible"):
            if it.get("fallback"):
                action = "归入「%s」（未匹配回退）" % " / ".join(it.get("categories") or [])
            else:
                label = _MODE_LABELS.get(it.get("mode"), it.get("mode") or "")
                action = "%s → %s" % (label, " / ".join(it.get("categories") or []))
            lines.append("%d. %s：%s" % (i, it.get("file"), action))
        else:
            detail = it.get("reason") or it.get("message") or it.get("error") or "保持不变"
            lines.append("%d. %s：保持不变（%s）" % (i, it.get("file"), detail))
    if len(items) > 40:
        lines.append("- … 其余 %d 本见计划明细" % (len(items) - 40))

    warnings = plan.get("warnings") or []
    if warnings:
        lines += ["", "#### 注意事项"] + ["- %s" % w for w in warnings]
    return "\n".join(lines)


def _report_markdown(report: Dict[str, Any]) -> str:
    summary = report.get("summary") or {}
    lines = [
        "# 图书整理报告",
        "",
        "- 报告编号：%s" % report.get("id", ""),
        "- 整理目录：%s" % report.get("directory", ""),
        "- 生成时间：%s" % report.get("generated_at", ""),
        "- 执行状态：%s" % ("已执行" if report.get("executed") else "未执行"),
        "",
        "## 汇总",
        "",
        "- 文件总数：%d" % summary.get("total", 0),
        "- 已分类：%d" % summary.get("classified", 0),
        "- 未匹配/无标签：%d" % summary.get("unmatched", 0),
        "- 失败：%d" % summary.get("errors", 0),
        "- 移动：%d" % summary.get("moved", 0),
        "- 复制（多分类）：%d" % summary.get("copied", 0),
        "- 去重：%d" % summary.get("deduplicated", 0),
        "- 跳过：%d" % summary.get("skipped", 0),
        "",
        "## 分类目录分布",
        "",
    ]
    groups = report.get("categories") or []
    if groups:
        for g in groups:
            tag = "（未匹配回退）" if g.get("fallback") else ""
            lines.append("- %s：%d 本%s" % (g.get("name"), g.get("count", 0), tag))
    else:
        lines.append("- 无")

    lines += ["", "## 逐本明细", ""]
    for i, it in enumerate(report.get("items") or [], 1):
        result = it.get("result")
        if result:
            label = _RESULT_LABELS.get(result, result)
        elif it.get("categories"):
            label = "未执行"
        else:
            label = "保持不变"
        targets = "、".join(t.get("dest", "") for t in (it.get("targets") or [])) or "—"
        lines.append("%d. **%s** → %s（%s）" % (i, it.get("file"), label, targets))
        detail = (it.get("result_message") or it.get("reason")
                  or it.get("message") or it.get("error"))
        if detail:
            lines.append("   - %s" % detail)

    warnings = report.get("warnings") or []
    if warnings:
        lines += ["", "## 注意事项", ""] + ["- %s" % w for w in warnings]
    return "\n".join(lines)


def _executed_response(report: Dict[str, Any]) -> str:
    summary = report.get("summary") or {}
    lines = [
        "**整理完成！**",
        "- 目录：`%s`" % report.get("directory", ""),
        "- 共处理 %d 本图书：已分类 %d 本，未匹配 %d 本，失败 %d 本。" % (
            summary.get("total", 0), summary.get("classified", 0),
            summary.get("unmatched", 0), summary.get("errors", 0)),
        "- 执行结果：移动 %d 本，复制 %d 本（多分类已复制到每个类别目录），去重 %d 本，跳过 %d 本。" % (
            summary.get("moved", 0), summary.get("copied", 0),
            summary.get("deduplicated", 0), summary.get("skipped", 0)),
    ]
    groups = report.get("categories") or []
    if groups:
        lines.append("- 分类目录：" + "、".join(
            "%s（%d）" % (g.get("name"), g.get("count", 0)) for g in groups))
    if summary.get("errors"):
        lines.append("- 有 %d 项失败，详见报告。" % summary.get("errors", 0))
    lines.append("- 报告编号：`%s`（可在「整理报告」中查看完整明细）。" % report.get("id", ""))
    return "\n".join(lines)


def _memory_note(state: Dict[str, Any], report: Optional[Dict[str, Any]],
                 report_id: Optional[str]) -> str:
    stage = state.get("stage") or ""
    directory = state.get("resolved_dir") or state.get("directory") or ""
    if report:
        s = report.get("summary") or {}
        return (
            "最近一次整理：目录 %s；共 %d 本，已分类 %d，未匹配 %d，移动 %d，复制 %d，"
            "去重 %d，跳过 %d，失败 %d；报告 %s。"
            % (report.get("directory", directory), s.get("total", 0), s.get("classified", 0),
               s.get("unmatched", 0), s.get("moved", 0), s.get("copied", 0),
               s.get("deduplicated", 0), s.get("skipped", 0), s.get("errors", 0),
               report_id or report.get("id", ""))
        )
    if stage == "cancelled":
        return "最近一次整理：用户取消了目录 %s 的整理计划，未修改任何文件。" % directory
    if stage == "empty":
        return "最近一次整理：目录 %s 中没有可处理的图书文件。" % directory
    if stage == "error" or state.get("error"):
        return "最近一次整理失败：目录 %s，原因：%s。" % (directory, state.get("error") or "未知错误")
    if stage == "no_action":
        return "最近一次整理：目录 %s 没有可执行的文件操作，未修改任何文件。" % directory
    return ""


# ---------------------------------------------------------------------- 节点实现
def load_context(state: Dict[str, Any]) -> Dict[str, Any]:
    _progress("loading", "正在加载会话上下文...")
    user_id = str(state.get("user_id") or "local")
    session_id = str(state.get("session_id") or "default")
    directory = str(state.get("directory") or "").strip()
    message = str(state.get("message") or "").strip()
    title = (directory or message)[:40] or "图书整理"
    try:
        store.ensure_session(session_id, user_id, title=title)
        if message and state.get("record_user_message", True):
            store.append_message(session_id, user_id, "user", message, agent_type="organizer")
        session = store.get_session(session_id) or {}
        memory = session.get("memory_summary") or ""
    except Exception:
        logger.exception("organizer.load_context_failed")
        memory = ""
    return {"stage": "loading", "started_at": _now_iso(), "memory": memory}


def scan_directory(state: Dict[str, Any]) -> Dict[str, Any]:
    opts = normalize_options(state.get("options"))
    directory = str(state.get("directory") or "").strip()
    if not directory:
        msg = "未提供图书目录路径，请告诉我要整理的本地目录。"
        _progress("error", msg)
        return {"stage": "error", "error": msg, "options": opts}

    tools = get_tool_client()
    _progress("scanning", "正在校验目录并扫描图书文件...")
    try:
        resolved = tools.call("files.resolve_directory", {"directory": directory})
    except Exception as exc:
        resolved = {"ok": False, "path": None, "error": str(exc)}
    if not resolved.get("ok"):
        msg = resolved.get("error") or ("目录不可用: %s" % directory)
        _progress("error", msg)
        return {"stage": "error", "error": msg, "options": opts}

    resolved_dir = str(resolved.get("path") or directory)
    try:
        scan = tools.call("files.scan_books", {
            "directory": resolved_dir,
            "extensions": opts.get("extensions"),
        })
    except Exception as exc:
        scan = {"ok": False, "files": [], "error": str(exc)}
    if not scan.get("ok"):
        msg = scan.get("error") or "扫描目录失败"
        _progress("error", msg)
        return {"stage": "error", "error": msg, "options": opts, "resolved_dir": resolved_dir}

    files = list(scan.get("files") or [])
    if not files:
        msg = "目录中没有可处理的图书文件"
        _progress("empty", "%s：%s" % (msg, resolved_dir))
        return {
            "stage": "empty", "error": None, "options": opts,
            "resolved_dir": resolved_dir, "files": [],
        }

    _progress("scanned", "共发现 %d 个图书文件，开始匹配豆瓣分类..." % len(files), total=len(files))
    return {
        "stage": "scanned", "error": None, "options": opts,
        "resolved_dir": resolved_dir, "files": files,
    }


async def classify_books(state: Dict[str, Any]) -> Dict[str, Any]:
    if state.get("stage") in ("error", "empty"):
        return {}
    opts = normalize_options(state.get("options"))
    settings = get_settings()
    root = str(state.get("resolved_dir") or state.get("directory") or "")
    files = list(state.get("files") or [])
    if not files:
        return {"stage": "empty", "error": None, "items": [], "options": opts}

    from book_organizer.douban import DoubanError
    from book_organizer.filename_parser import parse_filename

    tools = get_tool_client()
    service = build_douban_service(opts)
    douban_client = McpDoubanClient(tools)
    use_llm_refine = llm_enabled()
    parsed_list = [parse_filename(filename) for filename in files]

    # 批量初判：LLM 增强开启时先对所有样本统一做（不联网的）初判
    initials: List[Optional[Dict[str, Any]]] = [None] * len(files)
    if use_llm_refine:
        _progress(
            "classifying",
            "LLM 增强已开启：先批量初判，再并发检索多来源证据并由 LLM 归一/裁决",
        )
        try:
            initials = await batch_initial_judgments(parsed_list, concurrency=3)
        except Exception:
            logger.debug("organizer.batch_initial_failed", exc_info=True)
            initials = [None] * len(files)

    total = len(files)
    items: List[Dict[str, Any]] = []
    try:
        with use_douban_service(service):
            for idx, filename in enumerate(files, 1):
                parsed = parsed_list[idx - 1]
                try:
                    cls = await classify_book(
                        parsed,
                        douban_client,
                        max_tags=opts.get("max_tags", 3),
                        strategy=str(opts.get("strategy", "smart")),
                        min_score=float(opts.get("min_score", 0.72)),
                        no_cache=bool(opts.get("no_cache") or opts.get("refresh")),
                        initial=initials[idx - 1],
                        timeout=float(settings.classification_source_timeout),
                    )
                except DoubanError as exc:
                    cls = ClassificationOutcome(
                        parsed=parsed, status="error", error=str(exc), message=str(exc)
                    )
                except Exception as exc:
                    msg = "%s: %s" % (type(exc).__name__, exc)
                    cls = ClassificationOutcome(
                        parsed=parsed, status="error", error=msg,
                        message="处理失败: %s" % msg,
                    )

                categories = list(getattr(cls, "categories", []) or [])
                fallback = False
                if (not categories and opts.get("unmatched_dir")
                        and cls.status in ("unmatched", "untagged")):
                    categories = [opts["unmatched_dir"]]
                    fallback = True

                plan_info: Optional[Dict[str, Any]] = None
                plan_error: Optional[str] = None
                if categories:
                    try:
                        plan_info = await asyncio.to_thread(
                            tools.call, "files.plan_book",
                            {
                                "directory": root,
                                "filename": filename,
                                "categories": categories,
                                "fallback": fallback,
                                "keep_source": bool(opts.get("keep_source")),
                                "on_conflict": str(opts.get("on_conflict", "rename")),
                            },
                        )
                    except Exception as exc:
                        plan_error = "规划目标路径失败: %s" % exc

                item_status = cls.status
                error_text = cls.error
                message = cls.message
                if plan_error:
                    item_status = "error"
                    error_text = plan_error
                    message = plan_error
                    plan_info = None

                item = _build_item(
                    filename, parsed, cls, categories, fallback, plan_info,
                    item_status, error_text, message,
                )
                items.append(item)

                _emit({"type": "item", "index": idx, "total": total, "item": item})
                _progress(
                    "classifying", "已分析 %d/%d：%s" % (idx, total, filename),
                    index=idx, total=total,
                )
                await asyncio.sleep(0)
    except Exception as exc:
        logger.exception("organizer.classify_failed")
        msg = "分类过程失败: %s: %s" % (type(exc).__name__, exc)
        return {"stage": "error", "error": msg, "items": items, "options": opts}
    finally:
        service.close()

    counts = _classify_counts(items)
    _progress(
        "classified",
        "分类完成：已分类 %d，未匹配 %d，失败 %d"
        % (counts["classified"], counts["unmatched"], counts["errors"]),
    )
    return {"stage": "classified", "items": items, "options": opts}


def evaluate_plan(state: Dict[str, Any]) -> Dict[str, Any]:
    if state.get("stage") in ("error", "empty"):
        return {}
    items = list(state.get("items") or [])
    opts = normalize_options(state.get("options"))
    _progress("evaluating", "正在评估分类结果与文件操作计划...")

    groups: Dict[str, Dict[str, Any]] = {}
    for it in items:
        for cat in it.get("categories") or []:
            g = groups.get(cat)
            if g is None:
                g = {"name": cat, "count": 0, "files": [], "fallback": True}
                groups[cat] = g
            g["count"] += 1
            g["files"].append(it.get("file"))
            if not it.get("fallback"):
                g["fallback"] = False
    category_groups = list(groups.values())

    total = len(items)
    counts = _classify_counts(items)
    moves = sum(1 for it in items if it.get("feasible") and it.get("mode") == "move")
    copies = sum(1 for it in items if it.get("feasible") and it.get("mode") == "copy")
    dedupes = sum(1 for it in items if it.get("feasible") and it.get("mode") == "dedupe")
    skips = sum(1 for it in items if it.get("categories") and not it.get("feasible"))
    untouched = max(0, total - moves - copies - dedupes - skips)
    actions_preview = {
        "move": moves,
        "copy": copies,
        "dedupe": dedupes,
        "skip": skips,
        "untouched": untouched,
        "targets": sum(len(it.get("targets") or []) for it in items if it.get("feasible")),
    }

    unmatched_dir = opts.get("unmatched_dir")
    warnings: List[str] = []
    if counts["unmatched"] and not unmatched_dir:
        warnings.append(
            "有 %d 本书未匹配到豆瓣分类，将保留在根目录。" % counts["unmatched"]
        )
    if counts["errors"]:
        warnings.append(
            "有 %d 本书分类失败，未做任何改动，请检查文件名或网络后重试。" % counts["errors"]
        )
    low_conf_count = sum(1 for it in items if it.get("low_confidence"))
    if low_conf_count:
        warnings.append(
            "有 %d 本书为低置信分类，建议人工复核或补充检索后再执行。" % low_conf_count
        )
    if skips:
        warnings.append(
            "有 %d 本书因目标目录冲突被跳过（冲突策略：%s）。" % (skips, opts.get("on_conflict"))
        )
    rename_count = sum(
        1 for it in items for t in (it.get("targets") or []) if t.get("mode") == "rename"
    )
    if rename_count:
        warnings.append("目标目录存在同名文件，%d 个目标将自动重命名。" % rename_count)
    if opts.get("keep_source") and (copies or dedupes):
        warnings.append("已开启保留源文件：复制到分类目录后不会删除源文件。")
    if len(category_groups) > 12:
        warnings.append(
            "将创建 %d 个分类目录，数量较多，请确认分类是否符合预期。" % len(category_groups)
        )
    if not (moves or copies or dedupes):
        warnings.append("当前计划没有可执行的文件操作，不会修改任何文件。")

    return {
        "stage": "evaluated",
        "options": opts,
        "category_groups": category_groups,
        "warnings": warnings,
        "actions_preview": actions_preview,
    }


def generate_plan(state: Dict[str, Any]) -> Dict[str, Any]:
    if state.get("stage") in ("error", "empty"):
        return {}
    opts = normalize_options(state.get("options"))
    items = list(state.get("items") or [])
    groups = list(state.get("category_groups") or [])
    warnings = list(state.get("warnings") or [])
    actions = dict(state.get("actions_preview") or {})
    counts = _classify_counts(items)
    total = len(items)
    summary_text = _summary_text(
        total, counts["classified"], counts["unmatched"], counts["errors"], actions
    )
    can_execute = bool(actions.get("move") or actions.get("copy") or actions.get("dedupe"))
    plan: Dict[str, Any] = {
        "directory": state.get("resolved_dir") or state.get("directory") or "",
        "total": total,
        "classified": counts["classified"],
        "unmatched": counts["unmatched"],
        "errors": counts["errors"],
        "categories": groups,
        "warnings": warnings,
        "actions_preview": actions,
        "items": items,
        "options": public_options(opts),
        "keep_source": bool(opts.get("keep_source")),
        "on_conflict": str(opts.get("on_conflict", "rename")),
        "unmatched_dir": opts.get("unmatched_dir"),
        "can_execute": can_execute,
        "summary_text": summary_text,
    }
    plan["plan_text"] = _plan_text(plan)
    _emit({"type": "plan", "plan": plan})
    auto = bool(state.get("auto_confirm")) or bool(opts.get("auto_confirm"))
    if not can_execute:
        _progress("plan_ready", "整理计划已生成：没有可执行的文件操作")
    elif auto:
        _progress("plan_ready", "整理计划已生成，将自动执行")
    else:
        _progress("plan_ready", "整理计划已生成，等待你确认后执行")
    return {"plan": plan, "stage": "planned", "options": opts}


def await_confirm(state: Dict[str, Any]) -> Dict[str, Any]:
    plan = state.get("plan") or {}
    actions = plan.get("actions_preview") or {}
    prompt = (
        "即将整理目录「%s」：共 %d 本图书，计划移动 %d 本、复制 %d 本（多分类复制到每个类别目录）、"
        "去重 %d 本、跳过 %d 本。确认后才会修改文件，是否执行？"
        % (
            plan.get("directory", ""), plan.get("total", 0),
            actions.get("move", 0), actions.get("copy", 0),
            actions.get("dedupe", 0), actions.get("skip", 0),
        )
    )
    payload = interrupt({
        "type": "plan_confirmation",
        "prompt": prompt,
        "directory": plan.get("directory", ""),
        "summary": plan.get("summary_text", ""),
        "counts": actions,
    })
    if _parse_confirmation(payload):
        return {"confirmation": "confirm", "stage": "confirmed"}
    return {"confirmation": "cancel", "stage": "cancelled"}


async def execute_plan(state: Dict[str, Any]) -> Dict[str, Any]:
    plan = state.get("plan") or {}
    opts = normalize_options(state.get("options"))
    root = str(plan.get("directory") or state.get("resolved_dir") or state.get("directory") or "")
    items = [dict(it) for it in (state.get("items") or plan.get("items") or [])]
    tools = get_tool_client()
    total = len(items)
    executed = 0
    counts = {"moved": 0, "copied": 0, "deduplicated": 0, "skipped": 0, "errors": 0}
    results: List[Dict[str, Any]] = []
    _progress("executing", "确认完成，开始执行整理计划...")

    for idx, item in enumerate(items, 1):
        if not item.get("feasible") or not item.get("categories"):
            continue
        executed += 1
        try:
            result = await asyncio.to_thread(
                tools.call, "files.execute_book",
                {
                    "directory": root,
                    "filename": item.get("file"),
                    "categories": list(item.get("categories") or []),
                    "fallback": bool(item.get("fallback")),
                    "keep_source": bool(opts.get("keep_source")),
                    "on_conflict": str(opts.get("on_conflict", "rename")),
                },
            )
        except Exception as exc:
            result = {
                "status": "error", "actions": [],
                "message": "执行失败: %s: %s" % (type(exc).__name__, exc),
                "removed_source": False,
            }
        if not isinstance(result, dict):
            result = {"status": "error", "actions": [], "message": "执行结果异常", "removed_source": False}

        status = str(result.get("status") or "error")
        item["execution"] = result
        item["result"] = status
        item["result_message"] = str(result.get("message") or "")
        item["actions"] = list(result.get("actions") or [])
        if status in counts:
            counts[status] += 1
        else:
            counts["errors"] += 1
        results.append({
            "file": item.get("file"),
            "status": status,
            "message": item["result_message"],
            "actions": item["actions"],
        })
        _emit({"type": "item_result", "index": idx, "total": total,
               "file": item.get("file"), "result": item})
        _progress(
            "executing",
            "已处理 %d/%d：%s → %s" % (idx, total, item.get("file"), item["result_message"] or status),
            index=idx, total=total,
        )
        await asyncio.sleep(0)

    execution = {
        "executed": True,
        "total": executed,
        "moved": counts["moved"],
        "copied": counts["copied"],
        "deduplicated": counts["deduplicated"],
        "skipped": counts["skipped"],
        "errors": counts["errors"],
        "results": results,
    }
    plan_updated = dict(plan)
    plan_updated["items"] = items
    _progress(
        "executed",
        "整理执行完成：移动 %d，复制 %d，去重 %d，跳过 %d，失败 %d"
        % (counts["moved"], counts["copied"], counts["deduplicated"],
           counts["skipped"], counts["errors"]),
    )
    return {
        "items": items, "plan": plan_updated, "execution": execution,
        "stage": "executed", "options": opts,
    }


def generate_report(state: Dict[str, Any]) -> Dict[str, Any]:
    items = list(state.get("items") or [])
    plan = state.get("plan") or {}
    execution = state.get("execution") or {}
    opts = state.get("options") or {}
    counts = _classify_counts(items)
    class_errors = counts["errors"]
    exec_errors = int(execution.get("errors", 0) or 0)
    plan_skips = sum(1 for it in items if it.get("categories") and not it.get("feasible"))
    summary = {
        "total": len(items),
        "classified": counts["classified"],
        "unmatched": counts["unmatched"],
        "errors": class_errors + exec_errors,
        "classification_errors": class_errors,
        "execution_errors": exec_errors,
        "moved": int(execution.get("moved", 0) or 0),
        "copied": int(execution.get("copied", 0) or 0),
        "deduplicated": int(execution.get("deduplicated", 0) or 0),
        "skipped": int(execution.get("skipped", 0) or 0) + plan_skips,
    }
    report_id = store.new_report_id()
    report: Dict[str, Any] = {
        "id": report_id,
        "report_id": report_id,
        "session_id": str(state.get("session_id") or "default"),
        "user_id": str(state.get("user_id") or "local"),
        "directory": plan.get("directory") or state.get("resolved_dir") or state.get("directory") or "",
        "generated_at": _now_iso(),
        "executed": bool(execution.get("executed")),
        "cancelled": False,
        "status": "executed",
        "summary": summary,
        "items": items,
        "categories": plan.get("categories") or [],
        "warnings": plan.get("warnings") or [],
        "options": public_options(normalize_options(opts)),
        "summary_text": plan.get("summary_text") or "",
        "actions_preview": plan.get("actions_preview") or {},
        "execution": {
            key: execution.get(key) for key in
            ("executed", "total", "moved", "copied", "deduplicated", "skipped", "errors")
        },
    }
    report["response"] = _executed_response(report)
    markdown = _report_markdown(report)
    _emit({"type": "report", "report": report})
    return {
        "report": report, "report_id": report_id,
        "response": report["response"], "markdown": markdown,
        "stage": "executed", "options": opts,
    }


def generate_response(state: Dict[str, Any]) -> Dict[str, Any]:
    stage = state.get("stage") or ""
    plan = state.get("plan") or {}
    opts = normalize_options(state.get("options"))
    directory = state.get("resolved_dir") or state.get("directory") or "（未指定）"

    if stage == "cancelled":
        text = (
            "已取消整理，未修改任何文件。\n\n"
            "如需重新整理，可以再次发送目录路径，例如：`整理 %s`。" % directory
        )
        _progress("cancelled", "已取消执行，未修改任何文件")
        return {"response": text, "stage": "cancelled", "options": opts}

    if stage == "empty":
        text = (
            "目录 `%s` 中没有可处理的图书文件。\n\n支持的文件类型：%s"
            % (directory, opts.get("extensions") or "")
        )
        _progress("empty", "目录中没有可处理的图书文件")
        return {"response": text, "stage": "empty", "options": opts}

    if stage == "error" or state.get("error"):
        text = (
            "整理未能完成：%s\n\n未修改任何文件。请检查目录路径、网络或文件名后重试。"
            % (state.get("error") or "未知错误")
        )
        _progress("error", state.get("error") or "整理失败")
        return {"response": text, "stage": "error", "options": opts}

    lines = ["已完成分类分析，但**没有可执行的文件操作**，未修改任何文件。"]
    if plan:
        lines.append("- 目录：`%s`" % plan.get("directory", ""))
        lines.append("- %s" % plan.get("summary_text", ""))
        warnings = plan.get("warnings") or []
        for w in warnings:
            lines.append("- 注意：%s" % w)
        if not warnings:
            lines.append("- 未匹配或不可执行的文件均保留在根目录。")
    response = "\n".join(lines)
    _progress("no_action", "没有可执行的文件操作")
    return {"response": response, "stage": "no_action", "options": opts}


def save_report(state: Dict[str, Any]) -> Dict[str, Any]:
    report = state.get("report")
    if not report:
        return {}
    settings = get_settings()
    user_id = str(state.get("user_id") or "local")
    session_id = str(state.get("session_id") or "default")
    markdown = str(state.get("markdown") or "")
    try:
        store.ensure_session(session_id, user_id)
        report_id = store.save_report(
            report, user_id=user_id, session_id=session_id,
            markdown=markdown, status=str(report.get("status") or "executed"),
        )
        try:
            settings.reports_dir.mkdir(parents=True, exist_ok=True)
            path = settings.reports_dir / ("%s.json" % report_id)
            path.write_text(
                json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
            )
        except OSError:
            logger.warning("organizer.report_file_failed | report=%s", report_id)
        return {"report_id": report_id}
    except Exception:
        logger.exception("organizer.save_report_failed")
        return {"report_id": report.get("id")}


def save_memory(state: Dict[str, Any]) -> Dict[str, Any]:
    user_id = str(state.get("user_id") or "local")
    session_id = str(state.get("session_id") or "default")
    response = str(state.get("response") or "").strip()
    report = state.get("report")
    report_id = state.get("report_id") or (report.get("id") if report else None)
    note = _memory_note(state, report, report_id)
    try:
        store.ensure_session(session_id, user_id)
        if response:
            store.append_message(session_id, user_id, "assistant", response, agent_type="organizer")
        if note:
            store.update_session_memory(
                session_id, note, report_id=report_id if report else None
            )
    except Exception:
        logger.exception("organizer.save_memory_failed")
    return {"memory_note": note}


# ---------------------------------------------------------------------- 条件路由
def route_after_scan(state: Dict[str, Any]) -> str:
    if state.get("stage") in ("error", "empty"):
        return "generate_response"
    return "classify_books"


def route_after_classify(state: Dict[str, Any]) -> str:
    if state.get("stage") in ("error", "empty"):
        return "generate_response"
    return "evaluate_plan"


def route_after_plan(state: Dict[str, Any]) -> str:
    if state.get("stage") in ("error", "empty"):
        return "generate_response"
    plan = state.get("plan") or {}
    if not plan.get("can_execute"):
        return "generate_response"
    opts = state.get("options") or {}
    if state.get("auto_confirm") or opts.get("auto_confirm"):
        return "execute_plan"
    return "await_confirm"


def route_after_confirm(state: Dict[str, Any]) -> str:
    if state.get("confirmation") == "confirm":
        return "execute_plan"
    return "generate_response"
