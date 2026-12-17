# -*- coding: utf-8 -*-
"""整理选项的规范化（与 CLI 的 --max-tags / --strategy / --unmatched-dir 等参数对应）。"""
from __future__ import annotations

from typing import Any, Dict, List, Optional

from ...config import get_settings

PUBLIC_KEYS = (
    "max_tags",
    "strategy",
    "extensions",
    "unmatched_dir",
    "keep_source",
    "on_conflict",
    "min_score",
    "delay",
    "timeout",
    "retries",
    "refresh",
    "auto_confirm",
)


def _as_bool(value: Any, default: bool = False) -> bool:
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value)
    text = str(value).strip().lower()
    if text in ("1", "true", "yes", "y", "on", "是", "确认"):
        return True
    if text in ("0", "false", "no", "n", "off", "否", ""):
        return False
    return default


def normalize_options(
    raw: Optional[Dict[str, Any]] = None,
    overrides: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """合并默认值与用户选项，并做类型/范围校验（非法值回退到默认，不抛异常）。"""
    settings = get_settings()
    opts = settings.default_options()
    merged: Dict[str, Any] = {}
    if raw:
        merged.update(raw)
    if overrides:
        for key, value in overrides.items():
            if value is not None:
                merged[key] = value

    if "max_tags" in merged and merged["max_tags"] is not None:
        try:
            opts["max_tags"] = max(0, int(merged["max_tags"]))
        except (TypeError, ValueError):
            pass

    strategy = str(merged.get("strategy") or opts["strategy"]).strip().lower()
    if strategy in ("smart", "top"):
        opts["strategy"] = strategy

    if "extensions" in merged and merged["extensions"] is not None:
        raw_ext = merged["extensions"]
        if isinstance(raw_ext, (list, tuple, set)):
            text = ",".join(str(x).strip() for x in raw_ext if str(x).strip())
        else:
            text = str(raw_ext).strip()
        if text:
            opts["extensions"] = text

    if "unmatched_dir" in merged:
        value = merged["unmatched_dir"]
        if value is None or str(value).strip() == "":
            opts["unmatched_dir"] = None
        else:
            from book_organizer.organizer import sanitize_dirname

            clean = sanitize_dirname(str(value))
            opts["unmatched_dir"] = clean or None

    if "on_conflict" in merged:
        policy = str(merged["on_conflict"] or "").strip().lower()
        if policy in ("rename", "skip", "overwrite"):
            opts["on_conflict"] = policy

    if "min_score" in merged and merged["min_score"] is not None:
        try:
            score = float(merged["min_score"])
            opts["min_score"] = min(1.0, max(0.0, score))
        except (TypeError, ValueError):
            pass

    if "delay" in merged and merged["delay"] is not None:
        try:
            opts["delay"] = max(0.0, float(merged["delay"]))
        except (TypeError, ValueError):
            pass
    if "timeout" in merged and merged["timeout"] is not None:
        try:
            timeout = float(merged["timeout"])
            if timeout > 0:
                opts["timeout"] = timeout
        except (TypeError, ValueError):
            pass
    if "retries" in merged and merged["retries"] is not None:
        try:
            opts["retries"] = max(0, int(merged["retries"]))
        except (TypeError, ValueError):
            pass

    for key in ("keep_source", "refresh", "no_cache", "auto_confirm"):
        if key in merged:
            opts[key] = _as_bool(merged[key], opts.get(key, False))

    if merged.get("cache_file"):
        opts["cache_file"] = str(merged["cache_file"])

    return opts


def public_options(opts: Dict[str, Any]) -> Dict[str, Any]:
    """返回可展示/可持久化的选项（去掉缓存路径等实现细节）。"""
    result: Dict[str, Any] = {}
    for key in PUBLIC_KEYS:
        if key in opts:
            result[key] = opts[key]
    return result
