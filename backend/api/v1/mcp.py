# -*- coding: utf-8 -*-
"""MCP HTTP 端点：以 JSON-RPC 2.0 暴露 douban / files 两个工具服务。"""
from __future__ import annotations

from typing import Any, Dict

from fastapi import APIRouter, Body
from fastapi.responses import JSONResponse

from ...mcp import get_registry

router = APIRouter()


@router.get("")
def list_servers() -> Dict[str, Any]:
    return {"servers": get_registry().servers()}


@router.post("/{server}")
async def mcp_jsonrpc(server: str, payload: Any = Body(...)) -> JSONResponse:
    result = get_registry().jsonrpc(server, payload)
    return JSONResponse(result)
