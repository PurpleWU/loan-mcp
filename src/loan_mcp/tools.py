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


def _basis(args: dict) -> str:
    """
    【功能】取利率口径，缺省为名义年化
    【为什么这样写】口径必须显式从入参来，不能在公式里默认 ÷12。
      历史教训：同一道"10万6%36期"的题，按名义算 3042.19、按复利算 3035.00，
      工具如果自己悄悄选一个，对外解释时就会被质疑"你算的和合同不一样"。
    【使用方法】内部调用
    """
    from . import calc

    value = (args.get("rate_basis") or calc.RATE_BASIS_NOMINAL)
    if not isinstance(value, str):
        raise ValueError("rate_basis 应为字符串 nominal 或 effective")
    basis = value.strip().lower()
    if basis not in calc.RATE_BASES:
        raise ValueError(f"rate_basis 只能是 {' 或 '.join(calc.RATE_BASES)}")
    return basis


# ---------- 各工具的执行体 ----------

def _loan_payment(args: dict) -> dict:
    """【功能】等额本息 / 等额本金【使用方法】loan_payment 工具的 handler"""
    from . import calc

    method = args.get("method") or "equal_installment"
    principal = _num(args, "principal")
    rate = _to_rate(_num(args, "annual_rate"))
    months = _int(args, "months")
    basis = _basis(args)
    if method == "equal_principal":
        return {"method": method, "annual_rate": round(rate, 6), "rate_basis": basis,
                **calc.equal_principal(principal, rate, months, basis)}
    if method != "equal_installment":
        raise ValueError("method 只能是 equal_installment 或 equal_principal")
    return {"method": method, "annual_rate": round(rate, 6), "rate_basis": basis,
            **calc.equal_installment(principal, rate, months, basis)}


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
    basis = _basis(args)
    return {"annual_rate": round(rate, 6), "rate_basis": basis, "paid_months": paid,
            **calc.prepayment_saving(principal, rate, months, paid, amount, basis)}


def _loan_limits(args: dict) -> dict:
    """【功能】按月供反推可贷额度【使用方法】loan_limits 工具的 handler"""
    from . import calc

    income = _num(args, "monthly_income")
    dti = _to_rate(_num(args, "max_dti")) if args.get("max_dti") not in (None, "") else 0.4
    rate = _to_rate(_num(args, "annual_rate"))
    months = _int(args, "months")
    basis = _basis(args)
    payment = income * dti
    return {"monthly_payment": round(payment, 2), "max_dti": dti, "rate_basis": basis,
            **calc.borrowing_capacity(payment, rate, months, basis)}


def _true_cost(args: dict) -> dict:
    """【功能】真实成本拆解：车价 / 首付 / 合同额 / 月供 → 虚增额与真实年化【使用方法】true_cost 工具"""
    from . import calc

    car_price = _num(args, "car_price")
    down_payment = _num(args, "down_payment")
    contract_amount = _num(args, "contract_amount")
    monthly_payment = _num(args, "monthly_payment")
    months = _int(args, "months")
    upfront = _num(args, "upfront_paid") if args.get("upfront_paid") not in (None, "") else 0.0
    return calc.true_cost(car_price, down_payment, contract_amount, monthly_payment, months, upfront)


def _balance_schedule(args: dict) -> dict:
    """【功能】逐期剩余本金表，可叠加用户自填的残值锚点【使用方法】balance_schedule 工具"""
    from . import calc

    principal = _num(args, "principal")
    rate = _to_rate(_num(args, "annual_rate"))
    months = _int(args, "months")
    basis = _basis(args)
    step = int(args.get("step") or 1)
    anchors = args.get("residual_anchors") or None
    if anchors is not None and not isinstance(anchors, list):
        raise ValueError("residual_anchors 应为数组，如 [{\"month\":0,\"value\":120000}]")
    return {"annual_rate": round(rate, 6),
            **calc.balance_schedule(principal, rate, months, basis, anchors, step)}


def _case_lookup(args: dict) -> dict:
    """【功能】在判例库里按关键词或参数检索真实案例【使用方法】case_lookup 工具"""
    from . import cases

    return cases.lookup(
        keyword=(args.get("keyword") or "").strip(),
        min_gap_pct=float(args["min_gap_pct"]) if args.get("min_gap_pct") not in (None, "") else None,
        limit=int(args.get("limit") or 5),
    )


TOOLS: list[dict] = [
    {
        "name": "loan_payment",
        "description": (
            "算月供与总利息，支持等额本息和等额本金两种还款方式。"
            "annual_rate 传 0.06 或 6 都可以（都按 6% 处理）。"
            "rate_basis 选口径：nominal（默认，年化÷12，银行报价常用）或 effective（复利，央行IRR口径）。"
            "同样 10 万 6% 36 期，两者月供分别是 3042.19 和 3035.00，对账前先确认用哪个。"
            "等额本金会额外返回首月月供、末月月供和每月递减额。"
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "principal": {"type": "number", "description": "贷款本金，单位元"},
                "annual_rate": {"type": "number", "description": "年利率，0.06 或 6 都表示 6%"},
                "months": {"type": "integer", "description": "期数（月），如 36"},
                "method": {"type": "string", "description": "equal_installment（默认）或 equal_principal"},
                "rate_basis": {"type": "string", "description": "nominal（默认）或 effective"},
            },
            "required": ["principal", "annual_rate", "months"],
        },
        "handler": _loan_payment,
    },
    {
        "name": "true_apr",
        "description": (
            "把「月费率 X%」换算成真实年化利率（按现金流算 IRR）。"
            "例：10 万、36 期、月费率 0.5%，名义上年化 6%，复利实际 11.66%、单利 11.08%。"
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
                "rate_basis": {"type": "string", "description": "nominal（默认）或 effective"},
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
                "rate_basis": {"type": "string", "description": "nominal（默认）或 effective"},
            },
            "required": ["monthly_income", "annual_rate", "months"],
        },
        "handler": _loan_limits,
    },
    {
        "name": "true_cost",
        "description": (
            "二手车/分期场景的核心工具：把车价、首付、合同融资额、月供拆开，"
            "算出本金是否被虚增、客户真实承担的年化成本是多少。"
            "关键区别：contract_apr 是按合同融资额算的（机构口径），"
            "real_cost_apr 是按客户实际拿到的价值算的（真实成本），差额就是虚增本金与额外收费的代价。"
            "同时给复利（央行IRR口径）和单利（×12，投诉平台常用）两个年化。"
            "例：车价8万、首付1.5万、合同8.96万、月供2783、36期 → "
            "合同口径7.66%，真实成本35.36%，虚增2.46万。"
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "car_price": {"type": "number", "description": "车辆成交价（与车商谈定的价格）"},
                "down_payment": {"type": "number", "description": "客户自付首付"},
                "contract_amount": {"type": "number", "description": "贷款合同上的融资总额，通常大于车价减首付"},
                "monthly_payment": {"type": "number", "description": "每期还款额"},
                "months": {"type": "integer", "description": "期数（月）"},
                "upfront_paid": {"type": "number", "description": "首付之外另外掏的现金（单独转账的GPS费、服务费等），无则省略"},
            },
            "required": ["car_price", "down_payment", "contract_amount", "monthly_payment", "months"],
        },
        "handler": _true_cost,
    },
    {
        "name": "balance_schedule",
        "description": (
            "逐期列出还欠多少本金，可叠加用户自己提供的车辆估值，判断哪一期开始出现负资产"
            "（欠款超过车值）。工具不预测残值：residual_anchors 必须由调用方给出，"
            "锚点之间只做线性插值并标注 interpolated=true。不提供锚点则只输出余额表。"
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "principal": {"type": "number", "description": "贷款本金"},
                "annual_rate": {"type": "number", "description": "年利率，0.06 或 6"},
                "months": {"type": "integer", "description": "期数（月）"},
                "rate_basis": {"type": "string", "description": "nominal（默认）或 effective"},
                "step": {"type": "integer", "description": "每几期输出一行，默认 1"},
                "residual_anchors": {
                    "type": "array",
                    "description": "车辆估值锚点，如 [{\"month\":0,\"value\":120000},{\"month\":36,\"value\":76650}]，至少两个",
                    "items": {
                        "type": "object",
                        "properties": {
                            "month": {"type": "integer"},
                            "value": {"type": "number"},
                        },
                        "required": ["month", "value"],
                    },
                },
            },
            "required": ["principal", "annual_rate", "months"],
        },
        "handler": _balance_schedule,
    },
    {
        "name": "case_lookup",
        "description": (
            "检索内置的真实判例库：都是公开报道或投诉平台上的实际案例，"
            "含原始参数、来源链接、以及按本工具口径复算出的结果。"
            "用于回答「我这种情况算不算被虚增本金」「类似案例最后认定多少」。"
            "keyword 可按机构名、车型、关键词搜；min_gap_pct 只看合同口径与真实成本差额大于该值的案例。"
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "keyword": {"type": "string", "description": "机构名/车型/关键词，留空返回全部"},
                "min_gap_pct": {"type": "number", "description": "只看差额（百分点）不低于此值的案例"},
                "limit": {"type": "integer", "description": "最多返回几条，默认 5"},
            },
            "required": [],
        },
        "handler": _case_lookup,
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
