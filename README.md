# loan-mcp

贷款测算 MCP 服务。零第三方依赖，纯标准库，可以 stdio 本地跑，也可以挂 HTTP 托管。

## 项目简介

销售给你的贷款方案，最爱说「月费率 0.5%」。听起来年化 6%，把现金流摆开算，真实年化 11.66%。差的不是 5 个点，是你判断这笔钱贵不贵的依据。这个工具只做一件事：把各种口径换算成同一把尺子。

四个工具：

| 工具 | 解决什么 | 主要返回 |
| --- | --- | --- |
| `loan_payment` | 月供多少、总共还多少利息。支持等额本息 / 等额本金 | 月供、总还款、总利息；等额本金额外给首末月供与每月递减 |
| `true_apr` | 「月费率 X%」还原成真实年化（按现金流算 IRR，复利年化） | 月供、总手续费、月 IRR、年化百分比 |
| `prepay_saving` | 提前还一部分，保持月供不变缩期，能省多少、少还几个月 | 剩余本金、原剩余利息、新剩余利息、节省额、缩短月数 |
| `loan_limits` | 月收入能撑多少贷款（先按月供收入比算月供，再反推本金） | 可承受月供、可贷本金 |

口径说明：年化用复利 `(1+r)^12-1`，不是乘 12；剩余本金用年金公式，不用「本金 × 剩余比例」近似——等额本息前期利息占比高，近似会把提前还款的收益算少。

利率入参宽容：`annual_rate` 传 `6` 或 `0.06` 都按 6% 处理；月费率传 `0.5` 或 `0.005` 都按 0.5% 处理。

## 部署指南

要求 Python ≥ 3.10，无第三方依赖。

```bash
git clone <repo> && cd loan-mcp
pip install -e .
```

本地标准输入输出（Cursor / Claude Desktop 这类客户端用）：

```bash
python -m loan_mcp
```

HTTP 模式（托管用，默认 7860 端口）：

```bash
python -m loan_mcp --http --port 7860
```

自检（不连客户端，把 initialize / tools/list / tools/call 走一遍）：

```bash
python -m loan_mcp --selftest
```

Docker（云端托管用，仓库根目录已带 Dockerfile，监听 7860）：

```bash
docker build -t loan-mcp .
docker run -p 7860:7860 loan-mcp
curl -s localhost:7860/health
```

客户端配置示例（stdio）：

```json
{
  "mcpServers": {
    "loan-mcp": {
      "command": "python",
      "args": ["-m", "loan_mcp"]
    }
  }
}
```

HTTP 端点：`POST /mcp` 收 JSON-RPC 2.0；`GET /health` 返回服务状态与工具清单。Accept 里带 `text/event-stream` 时回 SSE，否则回 JSON。

测试：

```bash
pip install -e ".[dev]"
pytest --cov=loan_mcp
```

当前 52 个用例，覆盖率 94%（calc 100% / tools 95% / server 95% / http_app 91%）。

## 使用示例

**一、10 万、6%、36 期，月供多少**

```json
{"jsonrpc":"2.0","id":1,"method":"tools/call","params":{
  "name":"loan_payment",
  "arguments":{"principal":100000,"annual_rate":6,"months":36}}}
```

返回月供 3042.19，总利息 9518.97。

**二、销售说「月费率 0.5%，36 期」，真实年化多少**

```json
{"jsonrpc":"2.0","id":2,"method":"tools/call","params":{
  "name":"true_apr",
  "arguments":{"principal":100000,"months":36,"monthly_fee_rate":0.5}}}
```

返回月供 3277.78、总手续费 18000、月 IRR 0.92%、**真实年化 11.66%**。名义年化 6% 是把费率乘 12 得来的，不是资金成本。

**三、还了 12 期，提前还 3 万能省多少**

```json
{"jsonrpc":"2.0","id":3,"method":"tools/call","params":{
  "name":"prepay_saving",
  "arguments":{"principal":100000,"annual_rate":6,"months":36,
               "paid_months":12,"prepay_amount":30000}}}
```

返回剩余本金 68640.66，原剩余利息 4371.90，提前还后利息 1381.27，**省 2990.63 元，少还 10.8 个月**。

**四、月入 1 万，能贷多少**

```json
{"jsonrpc":"2.0","id":4,"method":"tools/call","params":{
  "name":"loan_limits",
  "arguments":{"monthly_income":10000,"annual_rate":6,"months":36}}}
```

默认月供收入比 40%，月供 4000，可贷本金约 13.15 万。

## 结构

```
src/loan_mcp/
  calc.py      纯函数：月供、IRR、剩余本金、提前还款、可贷额度
  tools.py     工具定义与 handler（进程内执行，不起子进程）
  server.py    JSON-RPC 2.0 分发：initialize / tools/list / tools/call / ping
  http_app.py  HTTP 传输层：POST /mcp（JSON 或 SSE）、GET /health
  __main__.py  CLI：stdio / --http / --selftest
tests/
  test_calc.py    数学基准与边界（24 例）
  test_server.py  协议分发、错误分层、HTTP 传输（28 例）
```

## License

MIT
