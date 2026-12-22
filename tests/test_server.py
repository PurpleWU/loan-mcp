"""协议与传输层单测：JSON-RPC 分发、工具错误分层、HTTP 端点。"""

from __future__ import annotations

import json
import threading
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer

import pytest

from loan_mcp.http_app import _Handler
from loan_mcp.server import ToolServer


def rpc(method, params=None, rid=1):
    return {"jsonrpc": "2.0", "id": rid, "method": method, "params": params or {}}


def call(name, **arguments):
    return rpc("tools/call", {"name": name, "arguments": arguments})


@pytest.fixture
def server():
    return ToolServer()


# ---------- 协议 ----------

def test_initialize(server):
    res = server.handle(rpc("initialize"))
    assert res["result"]["serverInfo"]["name"] == "loan-mcp"
    assert res["result"]["protocolVersion"]
    assert "tools" in res["result"]["capabilities"]


def test_initialize_version_matches_package(server):
    """serverInfo.version 必须与分发包版本同源，防止再次出现 0.1.1 代码报 0.1.0 的脱节。"""
    from importlib.metadata import version as dist_version

    from loan_mcp import __version__

    res = server.handle(rpc("initialize"))
    assert res["result"]["serverInfo"]["version"] == __version__
    assert __version__ == dist_version("loan-mcp")


def test_notification_has_no_response(server):
    assert server.handle({"jsonrpc": "2.0", "method": "notifications/initialized"}) is None


def test_ping(server):
    assert server.handle(rpc("ping"))["result"] == {}


def test_tools_list(server):
    tools = server.handle(rpc("tools/list"))["result"]["tools"]
    assert {t["name"] for t in tools} == {
        "loan_payment", "true_apr", "prepay_saving", "loan_limits",
        "true_cost", "balance_schedule", "case_lookup",
    }
    for t in tools:
        assert t["description"]
        assert t["inputSchema"]["type"] == "object"
        assert "handler" not in t


def test_unknown_method(server):
    assert server.handle(rpc("nope"))["error"]["code"] == -32601


def test_invalid_json(server):
    assert server.handle_line("{oops")["error"]["code"] == -32700


def test_non_dict_request(server):
    assert server.handle_line("[1,2]")["error"]["code"] == -32700


# ---------- 工具调用 ----------

def test_call_loan_payment(server):
    res = server.handle(call("loan_payment", principal=100000, annual_rate=6, months=36))
    payload = json.loads(res["result"]["content"][0]["text"])
    assert res["result"]["isError"] is False
    assert payload["monthly_payment"] == pytest.approx(3042.19, abs=0.02)


def test_rate_accepts_percent_and_decimal(server):
    """6 和 0.06 必须算出同一个结果。"""
    a = server.handle(call("loan_payment", principal=100000, annual_rate=6, months=36))
    b = server.handle(call("loan_payment", principal=100000, annual_rate=0.06, months=36))
    assert a["result"]["content"][0]["text"] == b["result"]["content"][0]["text"]


def test_monthly_fee_accepts_percent_and_decimal(server):
    """月费率 0.5 与 0.005 必须等价——这里不能沿用年利率的阈值。"""
    a = server.handle(call("true_apr", principal=100000, months=36, monthly_fee_rate=0.5))
    b = server.handle(call("true_apr", principal=100000, months=36, monthly_fee_rate=0.005))
    assert a["result"]["content"][0]["text"] == b["result"]["content"][0]["text"]


def test_call_true_apr(server):
    res = server.handle(call("true_apr", principal=100000, months=36, monthly_fee_rate=0.5))
    payload = json.loads(res["result"]["content"][0]["text"])
    assert payload["apr_percent"] == pytest.approx(11.66, abs=0.05)


def test_call_loan_limits(server):
    res = server.handle(call("loan_limits", monthly_income=10000, annual_rate=6, months=36))
    payload = json.loads(res["result"]["content"][0]["text"])
    # 月供 4000（40%）反推本金约 13.1 万
    assert payload["principal"] == pytest.approx(131482, rel=0.01)


def test_call_loan_limits_with_custom_dti(server):
    res = server.handle(call("loan_limits", monthly_income=10000, annual_rate=6,
                             months=36, max_dti=50))
    payload = json.loads(res["result"]["content"][0]["text"])
    assert payload["max_dti"] == pytest.approx(0.5)
    assert payload["monthly_payment"] == pytest.approx(5000)


def test_call_equal_principal(server):
    res = server.handle(call("loan_payment", principal=100000, annual_rate=6,
                             months=36, method="equal_principal"))
    payload = json.loads(res["result"]["content"][0]["text"])
    assert payload["method"] == "equal_principal"
    assert payload["first_payment"] == pytest.approx(3277.78, abs=0.02)


def test_call_prepay_saving(server):
    res = server.handle(call("prepay_saving", principal=100000, annual_rate=6, months=36,
                             paid_months=12, prepay_amount=30000))
    payload = json.loads(res["result"]["content"][0]["text"])
    assert payload["saving"] > 0
    assert payload["months_saved"] > 0


def test_negative_rate_is_error(server):
    res = server.handle(call("loan_payment", principal=100000, annual_rate=-1, months=36))
    assert res["result"]["isError"] is True


def test_unknown_method_arg_is_error(server):
    res = server.handle(call("loan_payment", principal=100000, annual_rate=6,
                             months=36, method="interest_only"))
    assert res["result"]["isError"] is True


def test_unknown_tool_is_error(server):
    res = server.handle(call("nope"))
    assert res["result"]["isError"] is True
    assert "不存在" in res["result"]["content"][0]["text"]


def test_missing_argument_is_error(server):
    res = server.handle(call("loan_payment", annual_rate=6, months=36))
    assert res["result"]["isError"] is True
    assert "参数错误" in res["result"]["content"][0]["text"]


def test_bad_value_is_error(server):
    res = server.handle(call("loan_payment", principal=-5, annual_rate=6, months=36))
    assert res["result"]["isError"] is True


# ---------- HTTP 传输 ----------

@pytest.fixture
def http_base():
    """【功能】起一个随机端口的 HTTP 服务，用完关掉"""
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    httpd.toolserver = ToolServer()
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{httpd.server_address[1]}"
    finally:
        httpd.shutdown()
        httpd.server_close()


def test_http_health(http_base):
    with urllib.request.urlopen(f"{http_base}/health") as r:
        data = json.loads(r.read())
    assert data["status"] == "ok"
    assert len(data["tools"]) == 7


def test_http_tool_call(http_base):
    body = json.dumps(call("loan_payment", principal=100000, annual_rate=6,
                           months=36)).encode()
    req = urllib.request.Request(f"{http_base}/mcp", data=body,
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req) as r:
        resp = json.loads(r.read())
    assert resp["result"]["isError"] is False
    assert "monthly_payment" in resp["result"]["content"][0]["text"]


def test_http_sse_when_accepted(http_base):
    """Accept 带 text/event-stream 时回 SSE，兼容两种客户端。"""
    body = json.dumps(rpc("tools/list", rid=9)).encode()
    req = urllib.request.Request(
        f"{http_base}/mcp", data=body,
        headers={"Content-Type": "application/json", "Accept": "text/event-stream"},
    )
    with urllib.request.urlopen(req) as r:
        assert r.headers["Content-Type"].startswith("text/event-stream")
        text = r.read().decode()
    assert text.startswith("event: message")
    assert '"id": 9' in text


def test_http_parse_error_returns_jsonrpc_error(http_base):
    req = urllib.request.Request(f"{http_base}/mcp", data=b"{bad",
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req) as r:
        resp = json.loads(r.read())
    assert resp["error"]["code"] == -32700


def test_http_root_and_404(http_base):
    with urllib.request.urlopen(f"{http_base}/") as r:
        assert b"loan-mcp" in r.read()
    with pytest.raises(urllib.error.HTTPError) as exc:
        urllib.request.urlopen(f"{http_base}/nope")
    assert exc.value.code == 404


def test_http_notification_returns_202(http_base):
    """notification 没有 id，HTTP 层回 202 空体。"""
    body = json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"}).encode()
    req = urllib.request.Request(f"{http_base}/mcp", data=body,
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req) as r:
        assert r.status == 202


# ---------- 入口 ----------

def test_selftest_exit_code(capsys):
    from loan_mcp.__main__ import main

    assert main(["--selftest"]) == 0
    assert "PASS" in capsys.readouterr().out


def test_stdio_loop_answers_and_exits():
    """喂两行请求，读到 EOF 就退出——模拟客户端握手。"""
    import io

    from loan_mcp.server import ToolServer

    lines = io.StringIO("\n".join([
        json.dumps(rpc("initialize", rid=1)),
        json.dumps(rpc("tools/list", rid=2)),
    ]) + "\n")
    out = io.StringIO()
    assert ToolServer().serve_stdio(stdin=lines, stdout=out) == 0
    responses = [json.loads(x) for x in out.getvalue().splitlines()]
    assert [r["id"] for r in responses] == [1, 2]
