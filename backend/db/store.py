# -*- coding: utf-8 -*-
"""SQLite 持久化：用户、会话、消息、整理报告。

（参考 EduAgent 的 PostgreSQL + SQLAlchemy 数据层，这里为了本地零依赖运行改用 stdlib sqlite3。）
"""
from __future__ import annotations

import json
import sqlite3
import uuid
from contextlib import contextmanager
from datetime import datetime
from typing import Any, Dict, Iterator, List, Optional

from ..auth.security import hash_password
from ..config import get_settings
from ..core.logger import get_logger

logger = get_logger(__name__)

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id TEXT PRIMARY KEY,
    username TEXT UNIQUE NOT NULL,
    password_hash TEXT NOT NULL,
    display_name TEXT NOT NULL DEFAULT '',
    role TEXT NOT NULL DEFAULT 'user',
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS sessions (
    id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL,
    title TEXT NOT NULL DEFAULT '',
    memory_summary TEXT NOT NULL DEFAULT '',
    last_report_id TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS messages (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id TEXT NOT NULL,
    user_id TEXT NOT NULL,
    role TEXT NOT NULL,
    content TEXT NOT NULL,
    agent_type TEXT,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_messages_session ON messages(session_id, id);
CREATE TABLE IF NOT EXISTS reports (
    id TEXT PRIMARY KEY,
    session_id TEXT,
    user_id TEXT NOT NULL,
    directory TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'executed',
    executed INTEGER NOT NULL DEFAULT 0,
    summary_json TEXT NOT NULL DEFAULT '{}',
    report_json TEXT NOT NULL DEFAULT '{}',
    markdown TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_reports_user ON reports(user_id, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_reports_session ON reports(session_id, created_at DESC);
"""

# 演示账号（README 中说明；可用环境变量关闭鉴权）
SEED_USERS = (
    ("u_student01", "student01", "123456", "同学", "user"),
    ("u_admin", "admin", "admin123", "管理员", "admin"),
)


def _now() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def _connect() -> sqlite3.Connection:
    path = get_settings().db_path
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path), timeout=15)
    conn.row_factory = sqlite3.Row
    return conn


@contextmanager
def _db() -> Iterator[sqlite3.Connection]:
    conn = _connect()
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


# ---------------------------------------------------------------------- 初始化
def init_db() -> None:
    settings = get_settings()
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    settings.reports_dir.mkdir(parents=True, exist_ok=True)
    with _db() as conn:
        conn.executescript(SCHEMA)
        for user_id, username, password, display, role in SEED_USERS:
            row = conn.execute(
                "SELECT id FROM users WHERE username = ?", (username,)
            ).fetchone()
            if row is None:
                conn.execute(
                    "INSERT INTO users(id, username, password_hash, display_name, role, created_at)"
                    " VALUES (?, ?, ?, ?, ?, ?)",
                    (user_id, username, hash_password(password), display, role, _now()),
                )
    logger.info("store.initialized | db=%s", settings.db_path)


# ---------------------------------------------------------------------- 用户
def _user_dict(row: Optional[sqlite3.Row]) -> Optional[Dict[str, Any]]:
    if row is None:
        return None
    return {
        "user_id": row["id"],
        "username": row["username"],
        "display_name": row["display_name"] or row["username"],
        "role": row["role"],
        "created_at": row["created_at"],
    }


def get_user_by_username(username: str) -> Optional[Dict[str, Any]]:
    with _db() as conn:
        row = conn.execute(
            "SELECT * FROM users WHERE username = ?", (str(username),)
        ).fetchone()
    return _user_dict(row)


def get_user_by_id(user_id: str) -> Optional[Dict[str, Any]]:
    with _db() as conn:
        row = conn.execute("SELECT * FROM users WHERE id = ?", (str(user_id),)).fetchone()
    return _user_dict(row)


def get_user_credentials(username: str) -> Optional[Dict[str, Any]]:
    """返回包含 password_hash 的完整行，仅供登录校验使用。"""
    with _db() as conn:
        row = conn.execute(
            "SELECT * FROM users WHERE username = ?", (str(username),)
        ).fetchone()
    if row is None:
        return None
    data = _user_dict(row)
    data["password_hash"] = row["password_hash"]
    return data


# ---------------------------------------------------------------------- 会话
def ensure_session(session_id: str, user_id: str, title: Optional[str] = None) -> Dict[str, Any]:
    now = _now()
    clean_title = (title or "").strip()[:60]
    with _db() as conn:
        row = conn.execute("SELECT * FROM sessions WHERE id = ?", (session_id,)).fetchone()
        if row is None:
            conn.execute(
                "INSERT INTO sessions(id, user_id, title, created_at, updated_at)"
                " VALUES (?, ?, ?, ?, ?)",
                (session_id, user_id, clean_title, now, now),
            )
        elif clean_title and not row["title"]:
            conn.execute(
                "UPDATE sessions SET title = ?, updated_at = ? WHERE id = ?",
                (clean_title, now, session_id),
            )
        row = conn.execute("SELECT * FROM sessions WHERE id = ?", (session_id,)).fetchone()
    return _session_dict(row)


def _session_dict(row: Optional[sqlite3.Row]) -> Optional[Dict[str, Any]]:
    if row is None:
        return None
    return {
        "id": row["id"],
        "user_id": row["user_id"],
        "title": row["title"],
        "memory_summary": row["memory_summary"],
        "last_report_id": row["last_report_id"],
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }


def get_session(session_id: str) -> Optional[Dict[str, Any]]:
    with _db() as conn:
        row = conn.execute("SELECT * FROM sessions WHERE id = ?", (session_id,)).fetchone()
    return _session_dict(row)


def list_sessions(user_id: str, limit: int = 50) -> List[Dict[str, Any]]:
    with _db() as conn:
        rows = conn.execute(
            "SELECT s.*, (SELECT COUNT(*) FROM messages m WHERE m.session_id = s.id) AS message_count"
            " FROM sessions s WHERE s.user_id = ? ORDER BY s.updated_at DESC, s.created_at DESC LIMIT ?",
            (user_id, int(limit)),
        ).fetchall()
    result = []
    for row in rows:
        item = _session_dict(row)
        item["message_count"] = row["message_count"]
        result.append(item)
    return result


def update_session_title(session_id: str, title: str) -> None:
    with _db() as conn:
        conn.execute(
            "UPDATE sessions SET title = ?, updated_at = ? WHERE id = ?",
            ((title or "").strip()[:60], _now(), session_id),
        )


def update_session_memory(
    session_id: str, summary: str, report_id: Optional[str] = None
) -> None:
    with _db() as conn:
        if report_id is not None:
            conn.execute(
                "UPDATE sessions SET memory_summary = ?, last_report_id = ?, updated_at = ? WHERE id = ?",
                ((summary or "")[:2000], report_id, _now(), session_id),
            )
        else:
            conn.execute(
                "UPDATE sessions SET memory_summary = ?, updated_at = ? WHERE id = ?",
                ((summary or "")[:2000], _now(), session_id),
            )


def touch_session(session_id: str) -> None:
    with _db() as conn:
        conn.execute(
            "UPDATE sessions SET updated_at = ? WHERE id = ?", (_now(), session_id)
        )


def delete_session(session_id: str, user_id: str) -> bool:
    with _db() as conn:
        row = conn.execute(
            "SELECT id FROM sessions WHERE id = ? AND user_id = ?", (session_id, user_id)
        ).fetchone()
        if row is None:
            return False
        conn.execute("DELETE FROM messages WHERE session_id = ?", (session_id,))
        conn.execute("DELETE FROM sessions WHERE id = ?", (session_id,))
    return True


# ---------------------------------------------------------------------- 消息
def append_message(
    session_id: str,
    user_id: str,
    role: str,
    content: str,
    agent_type: Optional[str] = None,
) -> int:
    now = _now()
    with _db() as conn:
        cur = conn.execute(
            "INSERT INTO messages(session_id, user_id, role, content, agent_type, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?)",
            (session_id, user_id, role, content or "", agent_type, now),
        )
        conn.execute(
            "UPDATE sessions SET updated_at = ? WHERE id = ?", (now, session_id)
        )
        return int(cur.lastrowid)


def get_messages(session_id: str, limit: int = 200) -> List[Dict[str, Any]]:
    with _db() as conn:
        rows = conn.execute(
            "SELECT * FROM (SELECT * FROM messages WHERE session_id = ? ORDER BY id DESC LIMIT ?)"
            " ORDER BY id ASC",
            (session_id, int(limit)),
        ).fetchall()
    return [
        {
            "id": row["id"],
            "session_id": row["session_id"],
            "role": row["role"],
            "content": row["content"],
            "agent_type": row["agent_type"],
            "created_at": row["created_at"],
        }
        for row in rows
    ]


# ---------------------------------------------------------------------- 报告
def new_report_id() -> str:
    return "rep_%s" % uuid.uuid4().hex[:12]


def save_report(
    report: Dict[str, Any],
    *,
    user_id: str,
    session_id: Optional[str],
    markdown: str = "",
    status: str = "executed",
) -> str:
    report_id = str(report.get("id") or new_report_id())
    report["id"] = report_id
    created_at = str(report.get("generated_at") or _now())
    summary = report.get("summary") or {}
    executed = 1 if report.get("executed") else 0
    with _db() as conn:
        conn.execute(
            "INSERT OR REPLACE INTO reports(id, session_id, user_id, directory, status, executed,"
            " summary_json, report_json, markdown, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                report_id,
                session_id,
                user_id,
                str(report.get("directory") or ""),
                status,
                executed,
                json.dumps(summary, ensure_ascii=False),
                json.dumps(report, ensure_ascii=False),
                markdown or "",
                created_at,
            ),
        )
        if session_id:
            conn.execute(
                "UPDATE sessions SET last_report_id = ?, updated_at = ? WHERE id = ?",
                (report_id, _now(), session_id),
            )
    return report_id


def _report_summary_from_row(row: sqlite3.Row) -> Dict[str, Any]:
    summary = {}
    report = {}
    try:
        summary = json.loads(row["summary_json"] or "{}")
    except ValueError:
        summary = {}
    try:
        report = json.loads(row["report_json"] or "{}")
    except ValueError:
        report = {}
    categories = [c.get("name") for c in (report.get("categories") or []) if isinstance(c, dict)]
    return {
        "id": row["id"],
        "session_id": row["session_id"],
        "directory": row["directory"],
        "status": row["status"],
        "executed": bool(row["executed"]),
        "created_at": row["created_at"],
        "summary": summary,
        "categories": categories,
    }


def list_reports(
    user_id: Optional[str] = None, limit: int = 50, session_id: Optional[str] = None
) -> List[Dict[str, Any]]:
    sql = "SELECT * FROM reports"
    clauses = []
    params: List[Any] = []
    if user_id:
        clauses.append("user_id = ?")
        params.append(user_id)
    if session_id:
        clauses.append("session_id = ?")
        params.append(session_id)
    if clauses:
        sql += " WHERE " + " AND ".join(clauses)
    sql += " ORDER BY created_at DESC, id DESC LIMIT ?"
    params.append(int(limit))
    with _db() as conn:
        rows = conn.execute(sql, params).fetchall()
    return [_report_summary_from_row(row) for row in rows]


def get_report(report_id: str, user_id: Optional[str] = None) -> Optional[Dict[str, Any]]:
    with _db() as conn:
        if user_id:
            row = conn.execute(
                "SELECT * FROM reports WHERE id = ? AND user_id = ?", (report_id, user_id)
            ).fetchone()
        else:
            row = conn.execute(
                "SELECT * FROM reports WHERE id = ?", (report_id,)
            ).fetchone()
    if row is None:
        return None
    result = _report_summary_from_row(row)
    try:
        result["report"] = json.loads(row["report_json"] or "{}")
    except ValueError:
        result["report"] = {}
    result["markdown"] = row["markdown"] or ""
    return result


def get_latest_report(
    session_id: Optional[str] = None, user_id: Optional[str] = None
) -> Optional[Dict[str, Any]]:
    """取某会话（或某用户）最新的一份完整报告。"""
    report_id = None
    if session_id:
        with _db() as conn:
            row = conn.execute(
                "SELECT last_report_id FROM sessions WHERE id = ?", (session_id,)
            ).fetchone()
        if row is not None and row["last_report_id"]:
            report_id = row["last_report_id"]
    if report_id:
        found = get_report(report_id, user_id=user_id)
        if found is not None:
            return found
    sql = "SELECT id FROM reports"
    clauses = []
    params: List[Any] = []
    if session_id:
        clauses.append("session_id = ?")
        params.append(session_id)
    if user_id:
        clauses.append("user_id = ?")
        params.append(user_id)
    if clauses:
        sql += " WHERE " + " AND ".join(clauses)
    sql += " ORDER BY created_at DESC, id DESC LIMIT 1"
    with _db() as conn:
        row = conn.execute(sql, params).fetchone()
    if row is None:
        return None
    return get_report(row["id"], user_id=user_id)


# ---------------------------------------------------------------------- 仪表盘
def dashboard_stats(user_id: str) -> Dict[str, Any]:
    reports = list_reports(user_id=user_id, limit=1000)
    total_reports = len(reports)
    totals = {
        "total": 0,
        "classified": 0,
        "unmatched": 0,
        "errors": 0,
        "moved": 0,
        "copied": 0,
        "deduplicated": 0,
        "skipped": 0,
    }
    category_set = set()
    for item in reports:
        summary = item.get("summary") or {}
        for key in totals:
            try:
                totals[key] += int(summary.get(key, 0) or 0)
            except (TypeError, ValueError):
                pass
        for cat in item.get("categories") or []:
            category_set.add(cat)
    return {
        "reports": total_reports,
        "books_total": totals["total"],
        "classified": totals["classified"],
        "unmatched": totals["unmatched"],
        "errors": totals["errors"],
        "moved": totals["moved"],
        "copied": totals["copied"],
        "deduplicated": totals["deduplicated"],
        "skipped": totals["skipped"],
        "categories": sorted(category_set),
        "category_count": len(category_set),
        "recent_reports": reports[:6],
    }
