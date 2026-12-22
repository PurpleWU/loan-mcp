"""
【为什么存在】把 calc 里的纯函数包成模型能调的工具：schema 给模型看，handler 进程内执行。
【功能】
  - TOOLS            4 个工具定义（name / description / inputSchema / handler）
  - tool_schemas()   剥掉 handler，只留协议字段
  - call_tool()      按名字执行
【使用方法】
  call_tool("loan_payment", {"principal": 100000, "annual_rate": 6, "months": 36})
【为什么这样写】和 04 不同：这里没有子进程，handler 是普通函数。
  因为工具只做算术、不依赖任何本地文件——这正是它能被云端托管的前提。
"""

from __future__ import annotations

from typing import Any, Callable


def _to_rate(value: Any) -> float:
    """
    【功能】把 6 和 0.06 都统一成年利率小数
    【为什么这样写】模型经常把 6% 传成 6，也可能传 0.06；
      统一在入口归一，比在每个工具里各判一次稳。
      阈值取 1：年利率大于 1 只能是百分数写法（0.5 确实是 50%，不能当 0.5% 处理）
    【使用方法】内部调用
    """
    rate = float(value)
    if rate < 0:
        raise ValueError("利率不能为负")
    return rate / 100 if rate > 1 else rate


def _to_monthly_fee(value: Any) -> float:
    """
    【功能】把月费率 0.5 和 0.005 都统一成 0.005
    【为什么这样写】月费率不能沿用年利率的阈值：0.5 在这里是"0.5%"而不是 50%，
      所以阈值降到 0.1——小数写法的月费率不会超过 10%（0.1）
    【使用方法】内部调用
    """
    fee = float(value)
    if fee < 0:
        raise ValueError("月费率不能为负")
    return fee / 100 if fee >= 0.1 else fee


def _num(args: dict, key: str) -> float:
    """【功能】取必填数值参数，缺失时抛可读错误【使用方法】内部调用"""
    if key not in args or args[key] in (None, ""):
        raise ValueError(f"缺少必填参数：{key}")
    try:
        return float(args[key])
    except (TypeError, ValueError) as exc:
        raise ValueError(f"参数 {key} 应为数字") from exc


def _int(args: dict, key: str) -> int:
    """【功能】取必填整数参数【使用方法】内部调用"""
    return int(_num(args, key))


# ---------- 各工具的执行体 ----------

def _loan_payment(args: dict) -> dict:
    """【功能】等额本息 / 等额本金【使用方法】loan_payment 工具的 handler"""
    from . import calc

    method = args.get("method") or "equal_installment"
    principal = _num(args, "principal")
    rate = _to_rate(_num(args, "annual_rate"))
    months = _int(args, "months")
    if method == "equal_principal":
        return {"method": method, "annual_rate": round(rate, 6),
                **calc.equal_principal(principal, rate, months)}
    if method != "equal_installment":
        raise ValueError("method 只能是 equal_installment 或 equal_principal")
    return {"method": method, "annual_rate": round(rate, 6),
            **calc.equal_installment(principal, rate, months)}


def _true_apr(args: dict) -> dict:
    """【功能】月费率 → 真实年化【使用方法】true_apr 工具的 handler"""
    from . import calc

    principal = _num(args, "principal")
    months = _int(args, "months")
    fee_rate = _to_monthly_fee(_num(args, "monthly_fee_rate"))
    return {"principal": principal, "months": months, "monthly_fee_rate": fee_rate,
            **calc.flat_to_apr(principal, months, fee_rate)}


def _prepay_saving(args: dict) -> dict:
    """【功能】提前还款节省测算【使用方法】prepay_saving 工具的 handler"""
    from . import calc

    principal = _num(args, "principal")
    rate = _to_rate(_num(args, "annual_rate"))
    months = _int(args, "months")
    paid = _int(args, "paid_months")
    amount = _num(args, "prepay_amount")
    return {"annual_rate": round(rate, 6), "paid_months": paid,
            **calc.prepayment_saving(principal, rate, months, paid, amount)}


def _loan_limits(args: dict) -> dict:
    """【功能】按月供反推可贷额度【使用方法】loan_limits 工具的 handler"""
    from . import calc

    income = _num(args, "monthly_income")
    dti = _to_rate(_num(args, "max_dti")) if args.get("max_dti") not in (None, "") else 0.4
    rate = _to_rate(_num(args, "annual_rate"))
    months = _int(args, "months")
    payment = income * dti
    return {"monthly_payment": round(payment, 2), "max_dti": dti,
            **calc.borrowing_capacity(payment, rate, months)}


TOOLS: list[dict] = [
    {
        "name": "loan_payment",
        "description": (
            "算月供与总利息，支持等额本息和等额本金两种还款方式。"
            "annual_rate 传 0.06 或 6 都可以（都按 6% 处理）。"
            "等额本金会额外返回首月月供、末月月供和每月递减额。"
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "principal": {"type": "number", "description": "贷款本金，单位元"},
                "annual_rate": {"type": "number", "description": "年利率，0.06 或 6 都表示 6%"},
                "months": {"type": "integer", "description": "期数（月），如 36"},
                "method": {"type": "string", "description": "equal_installment（默认）或 equal_principal"},
            },
            "required": ["principal", "annual_rate", "months"],
        },
        "handler": _loan_payment,
    },
    {
        "name": "true_apr",
        "description": (
            "把「月费率 X%」换算成真实年化利率（按现金流算 IRR）。"
            "例：10 万、36 期、月费率 0.5%，名义上年化 6%，实际年化约 11.7%。"
            "只要销售给的是一口价手续费，就用这个工具还原真实成本。"
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "principal": {"type": "number", "description": "贷款本金，单位元"},
                "months": {"type": "integer", "description": "期数（月）"},
                "monthly_fee_rate": {"type": "number", "description": "月费率，0.005 或 0.5 都表示每月 0.5%"},
            },
            "required": ["principal", "months", "monthly_fee_rate"],
        },
        "handler": _true_apr,
    },
    {
        "name": "prepay_saving",
        "description": (
            "算提前还一部分能省多少利息、少还几个月。"
            "口径：等额本息、保持月供不变、缩短期限。"
            "返回剩余本金、原剩余利息、新剩余利息、节省额与缩短月数。"
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "principal": {"type": "number", "description": "原始贷款本金"},
                "annual_rate": {"type": "number", "description": "年利率，0.06 或 6"},
                "months": {"type": "integer", "description": "原始总期数"},
                "paid_months": {"type": "integer", "description": "已还期数"},
                "prepay_amount": {"type": "number", "description": "计划提前还多少本金"},
            },
            "required": ["principal", "annual_rate", "months", "paid_months", "prepay_amount"],
        },
        "handler": _prepay_saving,
    },
    {
        "name": "loan_limits",
        "description": (
            "按月收入反推能贷多少：先按月供收入比（默认 40%）算可承受月供，"
            "再用年金公式反推本金。适合「我一个月能还 3000，能买多少钱的车」这类问题。"
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "monthly_income": {"type": "number", "description": "月收入，单位元"},
                "max_dti": {"type": "number", "description": "月供占收入上限，0.4 或 40 都表示 40%，默认 0.4"},
                "annual_rate": {"type": "number", "description": "年利率，0.06 或 6"},
                "months": {"type": "integer", "description": "期数（月）"},
            },
            "required": ["monthly_income", "annual_rate", "months"],
        },
        "handler": _loan_limits,
    },
]

_BY_NAME: dict[str, dict] = {t["name"]: t for t in TOOLS}


def tool_schemas() -> list[dict]:
    """【功能】返回给客户端的工具清单（不含 handler）【使用方法】tool_schemas()"""
    return [
        {"name": t["name"], "description": t["description"], "inputSchema": t["inputSchema"]}
        for t in TOOLS
    ]


def call_tool(name: str, args: dict) -> dict:
    """
    【功能】执行一个工具
    【返回】结果 dict
    【异常】工具不存在抛 KeyError；参数问题抛 ValueError
    【使用方法】call_tool("loan_payment", {...})
    """
    tool = _BY_NAME.get(name)
    if tool is None:
        raise KeyError(name)
    handler: Callable[[dict], dict] = tool["handler"]
    return handler(args or {})
