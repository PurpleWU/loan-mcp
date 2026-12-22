"""
【为什么存在】JSON-RPC 2.0 的最小实现：三个方法 + 错误分层，够 MCP 客户端握手与调用。
【功能】
  - ToolServer.handle()       处理一条请求 dict
  - ToolServer.handle_line()  处理一行原始文本
  - ToolServer.serve_stdio()  stdin 逐行读、stdout 逐行写
【使用方法】
  ToolServer().serve_stdio()
  server.handle({"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
【为什么这样写】和 04 同一套协议思路，但执行端换成了进程内函数：
  没有子进程、没有 venv 依赖，所以既能 stdio 也能被 HTTP 包起来托管。
"""

from __future__ import annotations

import json
import sys

from . import __version__
from .tools import call_tool, tool_schemas

PROTOCOL_VERSION = "2025-06-18"
SERVER_NAME = "loan-mcp"
SERVER_VERSION = __version__

PARSE_ERROR = -32700
METHOD_NOT_FOUND = -32601
INTERNAL_ERROR = -32603


class ToolServer:
    """【功能】MCP 协议处理核心【使用方法】ToolServer().serve_stdio()"""

    def handle(self, request: dict) -> dict | None:
        """
        【功能】处理一条 JSON-RPC 请求
        【返回】响应 dict；notification（无 id）返回 None
        【使用方法】handle({"jsonrpc": "2.0", "id": 1, "method": "ping"})
        """
        if not isinstance(request, dict):
            return _err(None, PARSE_ERROR, "Parse error: 请求必须是 JSON 对象")
        method = request.get("method")
        rid = request.get("id")
        params = request.get("params") or {}

        if rid is None:
            return None  # notification：按规范不响应

        if method == "initialize":
            return _ok(rid, {
                "protocolVersion": PROTOCOL_VERSION,
                "capabilities": {"tools": {"listChanged": False}},
                "serverInfo": {"name": SERVER_NAME, "version": SERVER_VERSION},
            })
        if method in ("ping", "notifications/initialized"):
            return _ok(rid, {})
        if method == "tools/list":
            return _ok(rid, {"tools": tool_schemas()})
        if method == "tools/call":
            return _ok(rid, self._call_tool(params))
        return _err(rid, METHOD_NOT_FOUND, f"Method not found: {method}")

    def handle_line(self, line: str) -> dict | None:
        """【功能】解析一行文本再分发【使用方法】handle_line('{"jsonrpc":"2.0",...}')"""
        text = line.strip()
        if not text:
            return None
        try:
            request = json.loads(text)
        except json.JSONDecodeError:
            return _err(None, PARSE_ERROR, "Parse error: 不是合法 JSON")
        return self.handle(request)

    def _call_tool(self, params: dict) -> dict:
        """
        【功能】执行工具调用，异常一律转成 isError
        【为什么这样写】工具失败要让模型看到原因并自己改参数，
          协议层失败会让客户端直接断连，两者不能混
        """
        name = params.get("name", "")
        args = params.get("arguments") or {}
        try:
            result = call_tool(name, args)
        except KeyError:
            return _tool_error(f"工具不存在：{name}")
        except ValueError as exc:
            return _tool_error(f"参数错误：{exc}")
        except Exception as exc:  # noqa: BLE001 兜底，不让 server 崩
            return _tool_error(f"执行失败：{type(exc).__name__}: {exc}")
        return {
            "content": [{"type": "text",
                         "text": json.dumps(result, ensure_ascii=False, indent=2)}],
            "isError": False,
        }

    def serve_stdio(self, stdin=None, stdout=None) -> int:
        """
        【功能】stdio 主循环，读到 EOF 退出
        【使用方法】ToolServer().serve_stdio()
        【为什么这样写】必须 flush：管道默认块缓冲，不 flush 客户端会一直等
        """
        stdin = stdin or sys.stdin
        stdout = stdout or sys.stdout
        for line in stdin:
            resp = self.handle_line(line)
            if resp is not None:
                stdout.write(json.dumps(resp, ensure_ascii=False) + "\n")
                stdout.flush()
        return 0


def _ok(rid, result: dict) -> dict:
    """【功能】成功响应【使用方法】内部调用"""
    return {"jsonrpc": "2.0", "id": rid, "result": result}


def _err(rid, code: int, message: str) -> dict:
    """【功能】错误响应【使用方法】内部调用"""
    return {"jsonrpc": "2.0", "id": rid, "error": {"code": code, "message": message}}


def _tool_error(message: str) -> dict:
    """【功能】工具级错误（MCP 规范：isError + content）【使用方法】内部调用"""
    return {"content": [{"type": "text", "text": message}], "isError": True}
