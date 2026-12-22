"""
【为什么存在】贷款产品最爱说的数字是"月费率 0.5%"——听起来年化 6%，
  实际现金流算下来年化 11% 以上。这个文件只做一件事：把所有口径算成同一把尺子。
【功能】
  - equal_installment   等额本息：月供、总利息、总还款
  - equal_principal     等额本金：首末月供、每月递减、总利息
  - irr_monthly         月度 IRR（二分法，零依赖）
  - flat_to_apr         月费率 → 真实年化（IRR）
  - prepayment_saving   提前还款能省多少利息
【使用方法】
  from loan_mcp.calc import flat_to_apr
  flat_to_apr(100000, 36, 0.005)   # → 年化 11.x%
【为什么这样写】全是纯函数、只用标准库：云端托管时不需要任何第三方包，
  也不会因为某个数据接口挂掉而不可用。
"""

from __future__ import annotations

import math

MONTHS_PER_YEAR = 12

# 【为什么要有两种口径】同一句"年化 6%"，机构和监管说的是两件事：
#   nominal   年化÷12 = 月息 0.5%。银行、车商报价的默认说法，也是合同上写的那个数。
#   effective 复利折算 (1+6%)^(1/12)-1 = 月息 0.4868%。央行〔2021〕第3号要求的 IRR 口径。
# 10 万 36 期，两者月供差 7 元（3042.19 vs 3035.00），总利息差约 260 元。
# 单个数字看不出问题，一旦拿去和平台对账，口径不同就是"你说的和我算的不一样"。
RATE_BASIS_NOMINAL = "nominal"
RATE_BASIS_EFFECTIVE = "effective"
RATE_BASES = (RATE_BASIS_NOMINAL, RATE_BASIS_EFFECTIVE)


def monthly_rate(annual_rate: float, basis: str = RATE_BASIS_NOMINAL) -> float:
    """
    【功能】年利率 → 月利率，按指定口径折算
    【参数】annual_rate: 年化小数（0.06 表示 6%）；basis: nominal（默认）或 effective
    【使用方法】monthly_rate(0.06)              # 0.005      名义
              monthly_rate(0.06, "effective")  # 0.004867   复利
    【为什么这样写】把口径选择收敛到一个函数，所有公式都必须从这里取月利率，
      这样"口径"永远是显式参数，不会在某个角落被悄悄写死成 ÷12。
    """
    if basis not in RATE_BASES:
        raise ValueError(f"rate_basis 只能是 {' 或 '.join(RATE_BASES)}")
    if annual_rate < 0:
        raise ValueError("利率不能为负")
    if basis == RATE_BASIS_NOMINAL:
        return annual_rate / MONTHS_PER_YEAR
    return (1 + annual_rate) ** (1 / MONTHS_PER_YEAR) - 1


def alternate_basis(basis: str) -> str:
    """【功能】返回另一种口径的名字【使用方法】alternate_basis("nominal") → "effective" """
    return RATE_BASIS_EFFECTIVE if basis == RATE_BASIS_NOMINAL else RATE_BASIS_NOMINAL


def equal_installment(
    principal: float,
    annual_rate: float,
    months: int,
    basis: str = RATE_BASIS_NOMINAL,
) -> dict:
    """
    【功能】等额本息
    【参数】principal: 本金；annual_rate: 年利率（0.06 表示 6%）；months: 期数
    【返回】{"monthly_payment","total_payment","total_interest"}
    【使用方法】equal_installment(100000, 0.06, 36)
    【为什么这样写】月供公式用未取整的值算总额，最后才 round，
      否则 36 期会累积出几毛钱的误差，对账时对不上。
    """
    _check(principal, months)
    r = monthly_rate(annual_rate, basis)
    if r == 0:
        payment = principal / months
    else:
        growth = (1 + r) ** months
        payment = principal * r * growth / (growth - 1)
    total = payment * months
    return {
        "monthly_payment": round(payment, 2),
        "total_payment": round(total, 2),
        "total_interest": round(total - principal, 2),
    }


def equal_principal(
    principal: float,
    annual_rate: float,
    months: int,
    basis: str = RATE_BASIS_NOMINAL,
) -> dict:
    """
    【功能】等额本金：本金均摊，利息按剩余本金计
    【返回】{"first_payment","last_payment","monthly_decrease","total_payment","total_interest"}
    【使用方法】equal_principal(100000, 0.06, 36)
    """
    _check(principal, months)
    r = monthly_rate(annual_rate, basis)
    part = principal / months
    interest = sum((principal - part * i) * r for i in range(months))
    return {
        "first_payment": round(part + principal * r, 2),
        "last_payment": round(part + part * r, 2),
        "monthly_decrease": round(part * r, 2),
        "total_payment": round(principal + interest, 2),
        "total_interest": round(interest, 2),
    }


def borrowing_capacity(
    monthly_payment: float,
    annual_rate: float,
    months: int,
    basis: str = RATE_BASIS_NOMINAL,
) -> dict:
    """
    【功能】按月供承受能力反推可贷本金（等额本息年金公式反过来用）
    【返回】{"principal","total_payment","total_interest"}
    【使用方法】borrowing_capacity(3000, 0.06, 36)   # 月供 3000 能贷多少
    【为什么这样写】买车的人先知道自己月供能出多少，再倒推车价与首付，
      这比"先定价再算月供"更接近真实决策顺序。
    """
    if monthly_payment <= 0:
        raise ValueError("可承受月供必须大于 0")
    if months <= 0 or int(months) != months:
        raise ValueError("期数必须是正整数")
    r = monthly_rate(annual_rate, basis)
    if r == 0:
        principal = monthly_payment * months
    else:
        growth = (1 + r) ** months
        principal = monthly_payment * (growth - 1) / (r * growth)
    total = monthly_payment * months
    return {
        "principal": round(principal, 2),
        "total_payment": round(total, 2),
        "total_interest": round(total - principal, 2),
    }


def irr_monthly(cashflows: list[float], tol: float = 1e-10, max_iter: int = 200) -> float:
    """
    【功能】月度内部收益率：让 NPV=0 的月利率
    【参数】cashflows: 第 0 期为负（放款），之后为正（还款）
    【返回】月利率；找不到解时抛 ValueError
    【使用方法】irr_monthly([-100000] + [3277.78] * 36)
    【为什么这样写】用二分而不是牛顿法：这笔现金流形状固定（先负后正），
      NPV 对利率单调递减，二分一定收敛，也不会因为初始值选偏而发散。
    """
    if len(cashflows) < 2 or cashflows[0] >= 0:
        raise ValueError("现金流必须第 0 期为负（放款），且至少两期")
    if all(cf >= 0 for cf in cashflows[1:]) is False:
        raise ValueError("第 1 期之后不应有负数（本工具不做混合现金流）")

    def npv(rate: float) -> float:
        return sum(cf / (1 + rate) ** i for i, cf in enumerate(cashflows))

    lo, hi = -0.9999, 1.0
    f_lo, f_hi = npv(lo), npv(hi)
    if f_lo * f_hi > 0:
        raise ValueError("该现金流在 (-100%, 100%) 区间内没有解")
    for _ in range(max_iter):
        mid = (lo + hi) / 2
        f_mid = npv(mid)
        if abs(f_mid) < tol:
            return mid
        if f_lo * f_mid <= 0:
            hi = mid
        else:
            lo, f_lo = mid, f_mid
    return (lo + hi) / 2


def annualize(monthly_rate: float) -> float:
    """
    【功能】月利率 → 年化（复利）
    【使用方法】annualize(0.0091)  # → 约 0.115
    【为什么这样写】不乘 12 而用复利：(1+r)^12-1 才是资金真实的一年成本
    """
    return (1 + monthly_rate) ** MONTHS_PER_YEAR - 1


def annualize_simple(monthly_rate: float) -> float:
    """
    【功能】月利率 → 年化（单利，×12）
    【使用方法】annualize_simple(0.021)  # → 0.252
    【为什么这样写】投诉平台、销售话术、部分合同用的都是这个口径。
      真实案例里出现过：复利算 28.31%、单利算 25.2%，同一笔贷款两个数，
      双方各拿一个互相指责。工具必须两个都给，否则没法对账。
    """
    return monthly_rate * MONTHS_PER_YEAR


def flat_to_apr(principal: float, months: int, monthly_fee_rate: float) -> dict:
    """
    【功能】月费率口径 → 真实年化（把"费率"还原成现金流再算 IRR）
    【参数】monthly_fee_rate: 月费率，0.005 表示"月费率 0.5%"
    【返回】{"monthly_payment","total_fee","monthly_irr","annual_irr","apr_percent"}
    【使用方法】flat_to_apr(100000, 36, 0.005)
    【为什么这样写】这是本工具存在的意义：同样的钱，按月费率算是 6%，
      按现金流算是 11%+，差的不是数字是判断。
    """
    _check(principal, months)
    total_fee = principal * monthly_fee_rate * months
    payment = (principal + total_fee) / months
    monthly = irr_monthly([-principal] + [payment] * months)
    annual = annualize(monthly)
    return {
        "monthly_payment": round(payment, 2),
        "total_fee": round(total_fee, 2),
        "monthly_irr": round(monthly, 6),
        "annual_irr": round(annual, 6),
        "apr_percent": round(annual * 100, 2),
        "apr_percent_simple": round(annualize_simple(monthly) * 100, 2),
    }


def remaining_balance(
    principal: float,
    annual_rate: float,
    months: int,
    paid: int,
    basis: str = RATE_BASIS_NOMINAL,
) -> float:
    """
    【功能】等额本息已还 paid 期后的剩余本金
    【使用方法】remaining_balance(100000, 0.06, 36, 12)
    【为什么这样写】不能简单用 本金×(1-paid/月数)——等额本息前期利息占比高，
      那样算会低估剩余本金，提前还款的节省额就被算少了。
    """
    _check(principal, months)
    if not 0 <= paid <= months:
        raise ValueError("已还期数必须在 0 到总期数之间")
    r = monthly_rate(annual_rate, basis)
    if r == 0:
        return principal * (1 - paid / months)
    payment = equal_installment(principal, annual_rate, months, basis)["monthly_payment"]
    growth = (1 + r) ** paid
    return principal * growth - payment * (growth - 1) / r


def prepayment_saving(
    principal: float,
    annual_rate: float,
    months: int,
    paid_months: int,
    prepay_amount: float,
    basis: str = RATE_BASIS_NOMINAL,
) -> dict:
    """
    【功能】提前还一部分后，保持月供不变、缩短期限，能省多少利息
    【返回】{"remaining_before","interest_before","interest_after","saving","months_saved"}
    【使用方法】prepayment_saving(100000, 0.06, 36, 12, 30000)
    【为什么这样写】只算"省了多少"而不给"该不该还"——判断留给用户，
      工具只负责把两条现金流都摆出来。
    """
    _check(principal, months)
    if paid_months >= months:
        raise ValueError("已还期数必须小于总期数")
    balance = remaining_balance(principal, annual_rate, months, paid_months, basis)
    if prepay_amount <= 0:
        raise ValueError("提前还款金额必须大于 0")
    if prepay_amount >= balance:
        raise ValueError(f"提前还款金额不能超过剩余本金 {balance:.2f}")

    payment = equal_installment(principal, annual_rate, months, basis)["monthly_payment"]
    left_months = months - paid_months
    interest_before = payment * left_months - balance

    r = monthly_rate(annual_rate, basis)
    new_balance = balance - prepay_amount
    if r == 0:
        new_months = new_balance / payment
    else:
        # 月供不变，用年金公式反推剩余期数。
        # 这里不用再判 ratio<=0：等额本息月供恒大于当期利息（payment = P·r·g/(g-1) > P·r），
        # 而 new_balance < P，所以 new_balance·r/payment 一定小于 1。
        ratio = 1 - new_balance * r / payment
        new_months = -math.log(ratio) / math.log(1 + r)
    interest_after = payment * new_months - new_balance
    return {
        "remaining_before": round(balance, 2),
        "payment": round(payment, 2),
        "interest_before": round(interest_before, 2),
        "interest_after": round(interest_after, 2),
        "saving": round(interest_before - interest_after, 2),
        "months_saved": round(left_months - new_months, 1),
    }


def true_cost(
    car_price: float,
    down_payment: float,
    contract_amount: float,
    monthly_payment: float,
    months: int,
    upfront_paid: float = 0.0,
) -> dict:
    """
    【功能】把"车价 / 首付 / 合同融资额 / 月供"拆开，还原客户真实承担的年化成本
    【参数】
      car_price        车辆成交价（客户与车商谈定的那个数）
      down_payment     客户自付首付
      contract_amount  贷款合同上写的融资总额（往往大于车价-首付）
      monthly_payment  每期还款额
      months           期数
      upfront_paid     首付之外客户另外掏的现金（单独转账的 GPS 费、服务费等）
    【返回】
      real_principal   客户真实应贷 = 车价 - 首付
      inflated_amount  虚增额 = 合同融资额 - 真实应贷
      contract_apr     按合同额与月供反解的年化（这是机构口径）
      real_cost_apr    按"客户净拿到多少价值"反解的年化（这是客户的真实成本）
      fair_payment     若只借真实应贷、按同一利率，月供应该是多少
      overpay_total    因为虚增，客户总共多付的钱
    【使用方法】true_cost(80000, 15000, 89600, 2783, 36)
    【为什么这样写】投诉里最常见的结构不是"利率造假"，而是"利率真实、本金虚增"。
      单看合同利率 7.4% 挑不出毛病，只有把本金差摊进现金流，35% 才会浮出来。
      所以这里必须两个口径都算，让"差额"自己说话。
    """
    _check(car_price, months)
    if down_payment < 0:
        raise ValueError("首付不能为负")
    if down_payment >= car_price:
        raise ValueError("首付不能大于等于车价")
    if contract_amount <= 0 or monthly_payment <= 0:
        raise ValueError("合同融资额与月供必须大于 0")
    if upfront_paid < 0:
        raise ValueError("额外自付费用不能为负")

    real_principal = car_price - down_payment
    inflated = contract_amount - real_principal
    net_received = real_principal - upfront_paid
    if net_received <= 0:
        raise ValueError("额外自付费用已达到或超过应贷本金，无法计算真实成本")

    contract_monthly_rate = irr_monthly([-contract_amount] + [monthly_payment] * months)
    real_monthly_rate = irr_monthly([-net_received] + [monthly_payment] * months)

    fair_payment = real_principal * contract_monthly_rate / (
        1 - (1 + contract_monthly_rate) ** -months
    ) if contract_monthly_rate > 0 else real_principal / months
    overpay = (monthly_payment - fair_payment) * months

    return {
        "car_price": round(car_price, 2),
        "down_payment": round(down_payment, 2),
        "contract_amount": round(contract_amount, 2),
        "real_principal": round(real_principal, 2),
        "inflated_amount": round(inflated, 2),
        "upfront_paid": round(upfront_paid, 2),
        "net_received": round(net_received, 2),
        "total_paid": round(monthly_payment * months + upfront_paid, 2),
        "contract_monthly_irr": round(contract_monthly_rate, 6),
        "contract_apr": round(annualize(contract_monthly_rate) * 100, 2),
        "contract_apr_simple": round(annualize_simple(contract_monthly_rate) * 100, 2),
        "real_cost_monthly_irr": round(real_monthly_rate, 6),
        "real_cost_apr": round(annualize(real_monthly_rate) * 100, 2),
        "real_cost_apr_simple": round(annualize_simple(real_monthly_rate) * 100, 2),
        "gap_pct": round((annualize(real_monthly_rate) - annualize(contract_monthly_rate)) * 100, 2),
        "fair_payment": round(fair_payment, 2),
        "overpay_total": round(overpay, 2),
        "note": (
            "contract_apr 是按合同融资额算的（机构口径）；"
            "real_cost_apr 是按客户实际得到的价值算的（真实成本）。"
            "两者差异全部来自本金虚增与额外收费，不是利率造假。"
            "带 _simple 后缀的是单利年化（月利率×12），投诉平台与销售话术常用此口径，"
            "不带后缀的是复利年化（央行〔2021〕第3号 IRR 口径）。同一笔贷款两个数都对，只是因为口径不同。"
        ),
    }


def balance_schedule(
    principal: float,
    annual_rate: float,
    months: int,
    basis: str = RATE_BASIS_NOMINAL,
    residual_anchors: list[dict] | None = None,
    step: int = 1,
) -> dict:
    """
    【功能】逐期输出"还欠多少"，可选叠加车辆估值，判断是否出现负资产
    【参数】
      residual_anchors  用户自己提供的残值锚点，形如
                        [{"month": 0, "value": 120000}, {"month": 36, "value": 76650}]
                        只在锚点之间线性插值，工具本身不预测残值
      step              每几期输出一行，默认 1
    【返回】{"schedule": [...], "underwater_from": 首次负资产的期数或 null, "residual_note": ...}
    【使用方法】balance_schedule(100000, 0.06, 36, "nominal", [{"month":0,"value":120000},{"month":36,"value":76650}])
    【为什么这样写】残值预测是商业数据商的生意，这里没有那个数据，也不假装有。
      所以设计成"余额由公式算、残值由用户给"，工具只负责把两条线摆在一起。
      这比给一个看起来精确、实际编造出来的穿越点要诚实得多。
    """
    _check(principal, months)
    if step <= 0:
        raise ValueError("step 必须大于 0")
    r = monthly_rate(annual_rate, basis)
    payment = equal_installment(principal, annual_rate, months, basis)["monthly_payment"]

    anchors = None
    note = "未提供残值锚点（residual_anchors），仅输出剩余本金，不做负资产判断"
    if residual_anchors:
        if len(residual_anchors) < 2:
            raise ValueError("residual_anchors 至少需要两个锚点")
        anchors = sorted(
            ({"month": int(a["month"]), "value": float(a["value"])} for a in residual_anchors),
            key=lambda a: a["month"],
        )
        for a in anchors:
            if not 0 <= a["month"] <= months:
                raise ValueError(f"锚点月份 {a['month']} 超出 0~{months} 范围")
        note = (
            f"残值来自你提供的 {len(anchors)} 个锚点，锚点之间线性插值（interpolated=true），"
            "不是实测值，也不是本工具的预测"
        )

    def residual_at(k: int) -> float | None:
        if not anchors:
            return None
        if k <= anchors[0]["month"]:
            return anchors[0]["value"]
        if k >= anchors[-1]["month"]:
            return anchors[-1]["value"]
        for a, b in zip(anchors, anchors[1:]):
            if a["month"] <= k <= b["month"]:
                span = b["month"] - a["month"]
                if span == 0:
                    return a["value"]
                ratio = (k - a["month"]) / span
                return a["value"] + (b["value"] - a["value"]) * ratio
        return None

    rows = []
    underwater_from = None
    for k in range(1, months + 1):
        prev_balance = (
            principal * (1 + r) ** (k - 1) - payment * ((1 + r) ** (k - 1) - 1) / r
            if r
            else principal - payment * (k - 1)
        )
        interest = prev_balance * r
        balance = prev_balance - (payment - interest)
        # 月供保留两位小数后，逐期累加会留下几分到几角的尾差；真实业务里这笔尾差
        # 在最后一期一次性补收或退还，所以末期直接归零，并把差额单独列出来。
        final_adjustment = None
        if k == months:
            if abs(balance) > 0.005:
                final_adjustment = round(balance, 2)
            balance = 0.0
        if k % step == 0 or k == months:
            residual = residual_at(k)
            row = {
                "month": k,
                "payment": round(payment, 2),
                "principal_part": round(payment - interest, 2),
                "interest": round(interest, 2),
                "balance": round(max(balance, 0), 2),
            }
            if residual is not None:
                row["residual"] = round(residual, 2)
                row["interpolated"] = True
                row["underwater"] = round(balance, 2) > residual
            if final_adjustment is not None:
                row["final_adjustment"] = final_adjustment
            rows.append(row)
        if residual_at(k) is not None and underwater_from is None and balance > residual_at(k):
            underwater_from = k

    return {
        "rate_basis": basis,
        "monthly_rate": round(r, 8),
        "monthly_payment": round(payment, 2),
        "residual_note": note,
        "underwater_from": underwater_from,
        "schedule": rows,
    }


def _check(principal: float, months: int) -> None:
    """【功能】入参兜底【使用方法】内部调用"""
    if principal <= 0:
        raise ValueError("本金必须大于 0")
    if months <= 0 or int(months) != months:
        raise ValueError("期数必须是正整数")
