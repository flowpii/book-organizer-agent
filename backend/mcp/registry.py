# -*- coding: utf-8 -*-
"""轻量 MCP 风格工具注册表。

参考 EduAgent 的 MCP 层（FastMCP 工具服务），本项目不引入额外 mcp 依赖，
而是用「注册表 + JSON-RPC 2.0」实现同等的工具边界：
- 工具按 server（douban / files）分组，供 Agent 通过统一客户端调用；
- 同时通过 HTTP 端点 POST /mcp/{server} 暴露标准 JSON-RPC 方法：
  initialize / ping / tools/list / tools/call。
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional

from ..core.exceptions import ToolError
from ..core.logger import get_logger

logger = get_logger(__name__)

PROTOCOL_VERSION = "2025-03-26"


@dataclass
class Tool:
    server: str
    name: str
    description: str
    input_schema: Dict[str, Any]
    handler: Callable[..., Any]

    @property
    def full_name(self) -> str:
        return "%s.%s" % (self.server, self.name)

    def spec(self) -> Dict[str, Any]:
        return {
            "name": self.name,
            "description": self.description,
            "inputSchema": self.input_schema,
        }


class ToolRegistry:
    def __init__(self) -> None:
        self._tools: Dict[str, Tool] = {}
        self._servers: Dict[str, str] = {}

    def register_server(self, server: str, description: str) -> None:
        self._servers[server] = description

    def register(
        self,
        server: str,
        name: str,
        description: str,
        input_schema: Dict[str, Any],
        handler: Callable[..., Any],
    ) -> None:
        tool = Tool(server=server, name=name, description=description,
                    input_schema=input_schema, handler=handler)
        self._tools[tool.full_name] = tool

    def servers(self) -> List[Dict[str, Any]]:
        result = []
        for server, desc in self._servers.items():
            tools = [t.spec() for t in self._tools.values() if t.server == server]
            result.append({"name": server, "description": desc, "tools": tools})
        return result

    def list_tools(self, server: Optional[str] = None) -> List[Dict[str, Any]]:
        tools = self._tools.values()
        if server is not None:
            tools = [t for t in tools if t.server == server]
        return [t.spec() for t in tools]

    def get(self, name: str) -> Tool:
        key = name.strip()
        tool = self._tools.get(key)
        if tool is None and "." not in key:
            matches = [t for t in self._tools.values() if t.name == key]
            if len(matches) == 1:
                tool = matches[0]
        if tool is None:
            raise ToolError("未知工具: %s" % name)
        return tool

    def call(self, name: str, arguments: Optional[Dict[str, Any]] = None) -> Any:
        tool = self.get(name)
        args = dict(arguments or {})
        try:
            return tool.handler(**args)
        except TypeError as exc:
            raise ToolError("工具 %s 参数错误: %s" % (name, exc)) from exc

    # ------------------------------------------------------------------ JSON-RPC
    def jsonrpc(self, server: str, payload: Any) -> Dict[str, Any]:
        if not isinstance(payload, dict):
            return self._rpc_error(None, -32600, "Invalid Request")
        req_id = payload.get("id")
        method = str(payload.get("method") or "")
        params = payload.get("params") or {}

        if server not in self._servers:
            return self._rpc_error(req_id, -32601, "未知的 MCP Server: %s" % server)
        if not isinstance(params, dict):
            return self._rpc_error(req_id, -32602, "params 必须是对象")

        try:
            if method == "initialize":
                return self._rpc_result(req_id, {
                    "protocolVersion": PROTOCOL_VERSION,
                    "serverInfo": {
                        "name": "BookAgent-%s" % server,
                        "version": "1.0.0",
                    },
                    "capabilities": {"tools": {}},
                })
            if method in ("notifications/initialized", "ping"):
                return self._rpc_result(req_id, {})
            if method == "tools/list":
                return self._rpc_result(req_id, {"tools": self.list_tools(server)})
            if method == "tools/call":
                name = str(params.get("name") or "")
                arguments = params.get("arguments") or {}
                if not isinstance(arguments, dict):
                    return self._rpc_error(req_id, -32602, "arguments 必须是对象")
                tool_name = name if "." in name else "%s.%s" % (server, name)
                try:
                    result = self.call(tool_name, arguments)
                except Exception as exc:
                    return self._rpc_result(req_id, {
                        "content": [{"type": "text", "text": str(exc)}],
                        "structuredContent": None,
                        "isError": True,
                    })
                text = json.dumps(result, ensure_ascii=False)
                return self._rpc_result(req_id, {
                    "content": [{"type": "text", "text": text}],
                    "structuredContent": result,
                    "isError": False,
                })
            return self._rpc_error(req_id, -32601, "Method not found: %s" % method)
        except Exception as exc:
            logger.exception("mcp.jsonrpc_failed | server=%s method=%s", server, method)
            return self._rpc_error(req_id, -32603, "工具服务内部错误: %s" % exc)

    @staticmethod
    def _rpc_result(req_id: Any, result: Any) -> Dict[str, Any]:
        return {"jsonrpc": "2.0", "id": req_id, "result": result}

    @staticmethod
    def _rpc_error(req_id: Any, code: int, message: str) -> Dict[str, Any]:
        return {"jsonrpc": "2.0", "id": req_id, "error": {"code": code, "message": message}}


registry = ToolRegistry()
_loaded = False


def get_registry() -> ToolRegistry:
    """确保内置 MCP 工具已注册（douban / files）。"""
    global _loaded
    if not _loaded:
        from . import douban_server, file_server  # noqa: F401
        _loaded = True
    return registry
