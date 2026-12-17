# -*- coding: utf-8 -*-
"""文件整理 MCP Server：resolve_directory / scan_books / plan_book / execute_book。

所有改动文件系统的操作都经过 book_organizer 引擎（原子复制、冲突处理、失败回滚），
工具本身只做参数校验与结果序列化。
"""
from __future__ import annotations

import os
from pathlib import Path
from typing import Any, Dict, List, Optional

from ..core.exceptions import ToolError
from .registry import registry

SERVER_NAME = "files"


def _rel(root: Path, path: Path) -> str:
    try:
        return path.relative_to(root).as_posix()
    except ValueError:
        return str(path)


def _resolve_root(directory: str) -> Path:
    raw = str(directory or "").strip().strip('"').strip("'")
    if not raw:
        raise ToolError("目录路径不能为空")
    root = Path(raw).expanduser()
    if not root.exists():
        raise ToolError("目录不存在: %s" % raw)
    if not root.is_dir():
        raise ToolError("路径不是目录: %s" % raw)
    return root.resolve()


def _check_filename(filename: str) -> str:
    name = str(filename or "").strip()
    if not name or Path(name).name != name or name in (".", ".."):
        raise ToolError("非法文件名: %r" % filename)
    return name


def tool_resolve_directory(directory: str) -> Dict[str, Any]:
    try:
        root = _resolve_root(directory)
        return {"ok": True, "path": str(root), "error": None}
    except ToolError as exc:
        return {"ok": False, "path": None, "error": str(exc)}


def tool_scan_books(directory: str, extensions: Optional[str] = None) -> Dict[str, Any]:
    from book_organizer.filename_parser import SUPPORTED_EXTENSIONS
    from book_organizer.organizer import OrganizerError, parse_extensions, scan_books

    try:
        root = _resolve_root(directory)
        exts = parse_extensions(extensions) if extensions else set(SUPPORTED_EXTENSIONS)
        if not exts:
            return {"ok": False, "directory": str(root), "files": [], "count": 0,
                    "error": "扩展名列表不能为空"}
        files = scan_books(root, exts)
        return {
            "ok": True,
            "directory": str(root),
            "files": [p.name for p in files],
            "count": len(files),
            "error": None,
        }
    except (ToolError, OrganizerError, OSError) as exc:
        return {"ok": False, "directory": str(directory or ""), "files": [], "count": 0,
                "error": str(exc)}


def _make_organizer(root: Path, keep_source: bool, on_conflict: str):
    from book_organizer.organizer import Organizer

    try:
        return Organizer(root, keep_source=bool(keep_source), on_conflict=str(on_conflict))
    except ValueError as exc:
        raise ToolError(str(exc)) from exc


def _serialize_plan(root: Path, plan) -> Dict[str, Any]:
    return {
        "file": Path(plan.source).name,
        "categories": list(plan.categories),
        "fallback": bool(plan.fallback),
        "feasible": bool(plan.feasible),
        "mode": plan.mode,
        "reason": plan.reason,
        "targets": [
            {
                "category": t.category,
                "dest": _rel(root, t.dest),
                "action": t.action,
                "mode": t.mode,
            }
            for t in plan.targets
        ],
    }


def tool_plan_book(
    directory: str,
    filename: str,
    categories: List[str],
    fallback: bool = False,
    keep_source: bool = False,
    on_conflict: str = "rename",
) -> Dict[str, Any]:
    """只读生成单本图书的移动/复制计划（不修改文件系统）。"""
    root = _resolve_root(directory)
    name = _check_filename(filename)
    source = root / name
    if not source.is_file():
        raise ToolError("源文件不存在: %s" % name)
    organizer = _make_organizer(root, keep_source, on_conflict)
    try:
        plan = organizer.make_plan(source, list(categories or []), fallback=bool(fallback))
    except OSError as exc:
        raise ToolError("规划目标路径失败: %s" % exc) from exc
    return _serialize_plan(root, plan)


def tool_execute_book(
    directory: str,
    filename: str,
    categories: List[str],
    fallback: bool = False,
    keep_source: bool = False,
    on_conflict: str = "rename",
) -> Dict[str, Any]:
    """执行单本图书的分类：单分类移动；多分类复制到每个目录后删除源文件。"""
    root = _resolve_root(directory)
    name = _check_filename(filename)
    source = root / name
    if not source.is_file():
        raise ToolError("源文件不存在: %s" % name)
    organizer = _make_organizer(root, keep_source, on_conflict)
    try:
        plan = organizer.make_plan(source, list(categories or []), fallback=bool(fallback))
        result = organizer.execute(plan)
    except OSError as exc:
        raise ToolError("执行失败: %s" % exc) from exc
    return {
        "status": result.status,
        "actions": list(result.actions),
        "message": result.message,
        "removed_source": bool(result.removed_source),
    }


def register(reg=None) -> None:
    reg = reg or registry
    reg.register_server(SERVER_NAME, "本地图书文件整理 MCP Server（扫描 / 规划 / 执行）")
    reg.register(
        SERVER_NAME,
        "resolve_directory",
        "校验本地目录是否存在并返回规范化的绝对路径。",
        {
            "type": "object",
            "properties": {"directory": {"type": "string", "description": "本地目录路径"}},
            "required": ["directory"],
        },
        tool_resolve_directory,
    )
    reg.register(
        SERVER_NAME,
        "scan_books",
        "扫描目录顶层的图书文件（不递归子目录），返回文件名列表。",
        {
            "type": "object",
            "properties": {
                "directory": {"type": "string", "description": "图书根目录"},
                "extensions": {"type": "string", "description": "逗号分隔的扩展名，缺省为内置电子书扩展名"},
            },
            "required": ["directory"],
        },
        tool_scan_books,
    )
    reg.register(
        SERVER_NAME,
        "plan_book",
        "只读生成单本图书的分类计划：目标分类目录、目标相对路径、移动/复制/去重/跳过动作。",
        {
            "type": "object",
            "properties": {
                "directory": {"type": "string", "description": "图书根目录"},
                "filename": {"type": "string", "description": "根目录下的文件名"},
                "categories": {"type": "array", "items": {"type": "string"},
                               "description": "分类目录名列表"},
                "fallback": {"type": "boolean", "description": "是否为未匹配回退分类"},
                "keep_source": {"type": "boolean", "description": "是否保留源文件"},
                "on_conflict": {"type": "string", "enum": ["rename", "skip", "overwrite"]},
            },
            "required": ["directory", "filename", "categories"],
        },
        tool_plan_book,
    )
    reg.register(
        SERVER_NAME,
        "execute_book",
        "按分类执行单本图书的整理：单分类移动；多分类复制到每个类别目录后删除源文件。",
        {
            "type": "object",
            "properties": {
                "directory": {"type": "string", "description": "图书根目录"},
                "filename": {"type": "string", "description": "根目录下的文件名"},
                "categories": {"type": "array", "items": {"type": "string"},
                               "description": "分类目录名列表"},
                "fallback": {"type": "boolean", "description": "是否为未匹配回退分类"},
                "keep_source": {"type": "boolean", "description": "是否保留源文件"},
                "on_conflict": {"type": "string", "enum": ["rename", "skip", "overwrite"]},
            },
            "required": ["directory", "filename", "categories"],
        },
        tool_execute_book,
    )


register()
