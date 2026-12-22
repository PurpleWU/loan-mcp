"""
【为什么存在】入口：默认 stdio（给 Cursor 这类本地客户端），--http 走托管模式。
【功能】
  - main()     解析参数并启动
  - selftest() 不连客户端，把协议三件套跑一遍
【使用方法】
  python -m loan_mcp                      # stdio
  python -m loan_mcp --http --port 7860   # HTTP（托管用）
  python -m loan_mcp --selftest           # 协议自检
"""

from __future__ import annotations

import argparse
import json
import sys

from .server import ToolServer


def _rpc(method: str, params: dict | None = None, rid: int = 1) -> dict:
    """【功能】拼一条请求【使用方法】_rpc("tools/list")"""
    return {"jsonrpc": "2.0", "id": rid, "method": method, "params": params or {}}


def selftest() -> int:
    """
    【功能】协议三件套自检：initialize / tools/list / tools/call
    【返回】0 全部通过
    【使用方法】python -m loan_mcp --selftest
    【为什么这样写】改完代码先跑自检，比开客户端快；协议结构错了这里就能暴露
    """
    server = ToolServer()
    checks = [
        ("initialize", _rpc("initialize", {"protocolVersion": "2025-06-18"}, 1),
         lambda r: "serverInfo" in r["result"]),
        ("tools/list", _rpc("tools/list", rid=2),
         lambda r: len(r["result"]["tools"]) == 7),
        ("tools/call", _rpc("tools/call", {
            "name": "loan_payment",
            "arguments": {"principal": 100000, "annual_rate": 6, "months": 36},
        }, 3), lambda r: "monthly_payment" in r["result"]["content"][0]["text"]),
        ("tools/call:true_cost", _rpc("tools/call", {
            "name": "true_cost",
            "arguments": {
                "car_price": 80000, "down_payment": 15000, "contract_amount": 89600,
                "monthly_payment": 2783, "months": 36,
            },
        }, 4), lambda r: "inflated_amount" in r["result"]["content"][0]["text"]),
        ("tools/call:case_lookup", _rpc("tools/call", {
            "name": "case_lookup",
            "arguments": {"limit": 1},
        }, 5), lambda r: "library_total" in r["result"]["content"][0]["text"]),
    ]
    for label, req, predicate in checks:
        resp = server.handle(req)
        ok = bool(resp) and "result" in resp and predicate(resp)
        print(f"[{'PASS' if ok else 'FAIL'}] {label}: "
              f"{json.dumps(resp, ensure_ascii=False)[:110]}")
        if not ok:
            return 1
    print("\n自检通过：协议三件套 + 7 个工具 available")
    return 0


def main(argv: list[str] | None = None) -> int:
    """
    【功能】命令行入口
    【使用方法】python -m loan_mcp [--http] [--port 7860] [--selftest]
    """
    parser = argparse.ArgumentParser(prog="loan-mcp",
                                     description="贷款测算 MCP（零依赖，可托管）")
    parser.add_argument("--http", action="store_true", help="以 HTTP 模式运行（托管用）")
    parser.add_argument("--host", default="0.0.0.0", help="HTTP 监听地址")
    parser.add_argument("--port", type=int, default=7860, help="HTTP 端口，默认 7860")
    parser.add_argument("--selftest", action="store_true", help="协议自检后退出")
    args = parser.parse_args(argv)

    if args.selftest:
        return selftest()
    if args.http:
        from .http_app import serve_http

        serve_http(args.host, args.port)
        return 0
    return ToolServer().serve_stdio()


if __name__ == "__main__":
    sys.exit(main())
