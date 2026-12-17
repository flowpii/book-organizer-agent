# -*- coding: utf-8 -*-
"""BookAgent 应用入口：FastAPI + SSE + MCP + 前端静态资源 + SPA 回退。

启动方式：
  python -m backend.main
  # 或
  uvicorn backend.main:app --host 127.0.0.1 --port 8000
"""
from __future__ import annotations

import sys
from contextlib import asynccontextmanager
from pathlib import Path
from typing import AsyncIterator

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from .api.router import api_router
from .api.v1 import mcp as mcp_api
from .config import get_settings
from .core.logger import configure_logging, get_logger
from .core.memory import reset_memory_savers  # noqa: F401  (导出便于测试)
from .db.store import init_db
from .mcp import get_tool_client
from .mcp.douban_server import reset_default_service

logger = get_logger(__name__)


@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
    configure_logging()
    settings = get_settings()
    init_db()
    # 预热 MCP 工具注册表（douban / files）
    servers = get_tool_client().servers()
    logger.info(
        "server.startup | app=%s env=%s auth_enabled=%s llm_enabled=%s mcp_servers=%s",
        settings.app_name, settings.app_env, settings.auth_enabled,
        settings.llm_enabled, [s["name"] for s in servers],
    )
    try:
        yield
    finally:
        reset_default_service()
        logger.info("server.shutdown")


app = FastAPI(
    title="BookAgent · 智能图书整理助手",
    version=get_settings().app_version,
    description=(
        "参考 EduAgent 架构实现的多 Agent 本地图书分类智能体："
        "根据豆瓣网标签对本地目录电子书分类，单分类移动、多标签复制到每个类别目录；"
        "支持执行前人工确认（HitL）、SSE 流式进度、整理报告与报告问答。"
    ),
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(api_router, prefix="/api/v1")
app.include_router(mcp_api.router, prefix="/mcp", tags=["mcp"])


@app.get("/api/health")
def health() -> dict:
    settings = get_settings()
    return {
        "status": "ok",
        "app": settings.app_name,
        "version": settings.app_version,
        "auth_enabled": settings.auth_enabled,
        "llm_enabled": settings.llm_enabled,
    }


# ---------------------------------------------------------------------- 前端静态资源
_dist = get_settings().frontend_dist
_dist_resolved = _dist.resolve() if _dist.exists() else _dist
if (_dist / "assets").is_dir():
    app.mount("/assets", StaticFiles(directory=str(_dist / "assets")), name="assets")


def _safe_dist_file(full_path: str) -> Path | None:
    if not full_path or not _dist.exists():
        return None
    try:
        candidate = (_dist / full_path).resolve()
        candidate.relative_to(_dist_resolved)
    except (ValueError, OSError):
        return None
    return candidate if candidate.is_file() else None


@app.get("/{full_path:path}", include_in_schema=False)
async def spa_fallback(full_path: str):
    if full_path == "api" or full_path.startswith("api/") or full_path == "mcp" or full_path.startswith("mcp/"):
        return JSONResponse({"detail": "Not Found"}, status_code=404)
    found = _safe_dist_file(full_path)
    if found is not None:
        return FileResponse(str(found))
    index = _dist / "index.html"
    if index.is_file():
        return FileResponse(str(index))
    return JSONResponse(
        {
            "message": "BookAgent 后端已启动，但前端尚未构建。",
            "hint": "请进入 frontend 目录执行 npm install && npm run build；API 文档见 /docs。",
        },
        status_code=200,
    )


def main() -> None:
    import uvicorn

    settings = get_settings()
    uvicorn.run(
        "backend.main:app",
        host=settings.host,
        port=settings.port,
        reload=False,
        log_level="info",
    )


if __name__ == "__main__":
    main()
