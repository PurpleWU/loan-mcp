"""
【为什么存在】MCP 本来是 stdio 协议，云端托管只能给一个 HTTP 端点。
  这一层把 ToolServer 包成 HTTP：POST /mcp 收 JSON-RPC，GET /health 给探活。
【功能】
  - serve_http()  用标准库起 HTTP 服务，默认 0.0.0.0:7860
【使用方法】
  python -m loan_mcp --http --port 7860
  curl -s localhost:7860/mcp -H 'Content-Type: application/json' \
       -d '{"jsonrpc":"2.0","id":1,"method":"tools/list"}'
【为什么这样写】
  1) 只用标准库：托管环境不需要 pip install 任何东西，冷启动最快
  2) 同时支持 JSON 与 SSE：Accept 里带 text/event-stream 就回 SSE，否则回 JSON，
     两种 MCP 客户端都能连
  3) 默认端口 7860：魔搭创空间只认这个端口（8080 被平台占用）
"""

from __future__ import annotations

import json
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from .server import PARSE_ERROR, SERVER_NAME, ToolServer, _err
from .tools import tool_schemas

DEFAULT_PORT = 7860
PROTOCOL_PATHS = ("/mcp", "/rpc", "/")


class _Handler(BaseHTTPRequestHandler):
    """【功能】把 HTTP 请求转成 JSON-RPC【使用方法】由 serve_http 挂载"""

    protocol_version = "HTTP/1.1"
    server_version = "loan-mcp/0.1"

    def do_GET(self) -> None:  # noqa: N802 标准库约定
        path = self.path.split("?")[0]
        if path in ("/health", "/healthz"):
            self._send_json(200, {"status": "ok", "server": SERVER_NAME,
                                  "tools": [t["name"] for t in tool_schemas()]})
        elif path == "/":
            self._send_text(200, "loan-mcp: POST JSON-RPC to /mcp, GET /health\n")
        else:
            self._send_json(404, {"error": "not found"})

    def do_POST(self) -> None:  # noqa: N802
        if self.path.split("?")[0] not in PROTOCOL_PATHS:
            self._send_json(404, {"error": "not found"})
            return
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length) if length else b""
        try:
            request = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            self._send_json(200, _err(None, PARSE_ERROR, "Parse error: 不是合法 JSON"))
            return

        response = self.server.toolserver.handle(request)
        if response is None:
            # notification：按规范不响应，给个空的 202
            self.send_response(202)
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        if "text/event-stream" in (self.headers.get("Accept") or ""):
            self._send_sse(response)
        else:
            self._send_json(200, response)

    def log_message(self, fmt: str, *args) -> None:
        """【功能】压掉默认访问日志【为什么这样写】避免刷屏，也避免混进 stdout"""
        return

    # ---------- 输出 ----------

    def _send_json(self, status: int, payload: dict) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _send_sse(self, payload: dict) -> None:
        body = ("event: message\ndata: "
                + json.dumps(payload, ensure_ascii=False) + "\n\n").encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _send_text(self, status: int, text: str) -> None:
        body = text.encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "text/plain; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


def serve_http(host: str = "0.0.0.0", port: int = DEFAULT_PORT) -> None:
    """
    【功能】起 HTTP 服务并阻塞
    【使用方法】serve_http("0.0.0.0", 7860)
    【为什么这样写】用 ThreadingHTTPServer：单线程下慢请求会把健康探活也堵住
    """
    httpd = ThreadingHTTPServer((host, port), _Handler)
    httpd.toolserver = ToolServer()
    print(f"loan-mcp http on {host}:{port}  (POST /mcp, GET /health)",
          file=sys.stderr, flush=True)
    httpd.serve_forever()
