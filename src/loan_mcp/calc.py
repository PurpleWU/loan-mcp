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


def equal_installment(principal: float, annual_rate: float, months: int) -> dict:
    """
    【功能】等额本息
    【参数】principal: 本金；annual_rate: 年利率（0.06 表示 6%）；months: 期数
    【返回】{"monthly_payment","total_payment","total_interest"}
    【使用方法】equal_installment(100000, 0.06, 36)
    【为什么这样写】月供公式用未取整的值算总额，最后才 round，
      否则 36 期会累积出几毛钱的误差，对账时对不上。
    """
    _check(principal, months)
    r = annual_rate / MONTHS_PER_YEAR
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


def equal_principal(principal: float, annual_rate: float, months: int) -> dict:
    """
    【功能】等额本金：本金均摊，利息按剩余本金计
    【返回】{"first_payment","last_payment","monthly_decrease","total_payment","total_interest"}
    【使用方法】equal_principal(100000, 0.06, 36)
    """
    _check(principal, months)
    r = annual_rate / MONTHS_PER_YEAR
    part = principal / months
    interest = sum((principal - part * i) * r for i in range(months))
    return {
        "first_payment": round(part + principal * r, 2),
        "last_payment": round(part + part * r, 2),
        "monthly_decrease": round(part * r, 2),
        "total_payment": round(principal + interest, 2),
        "total_interest": round(interest, 2),
    }


def borrowing_capacity(monthly_payment: float, annual_rate: float, months: int) -> dict:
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
    r = annual_rate / MONTHS_PER_YEAR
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
    }


def remaining_balance(principal: float, annual_rate: float, months: int, paid: int) -> float:
    """
    【功能】等额本息已还 paid 期后的剩余本金
    【使用方法】remaining_balance(100000, 0.06, 36, 12)
    【为什么这样写】不能简单用 本金×(1-paid/月数)——等额本息前期利息占比高，
      那样算会低估剩余本金，提前还款的节省额就被算少了。
    """
    _check(principal, months)
    if not 0 <= paid <= months:
        raise ValueError("已还期数必须在 0 到总期数之间")
    r = annual_rate / MONTHS_PER_YEAR
    if r == 0:
        return principal * (1 - paid / months)
    payment = equal_installment(principal, annual_rate, months)["monthly_payment"]
    growth = (1 + r) ** paid
    return principal * growth - payment * (growth - 1) / r


def prepayment_saving(
    principal: float,
    annual_rate: float,
    months: int,
    paid_months: int,
    prepay_amount: float,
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
    balance = remaining_balance(principal, annual_rate, months, paid_months)
    if prepay_amount <= 0:
        raise ValueError("提前还款金额必须大于 0")
    if prepay_amount >= balance:
        raise ValueError(f"提前还款金额不能超过剩余本金 {balance:.2f}")

    payment = equal_installment(principal, annual_rate, months)["monthly_payment"]
    left_months = months - paid_months
    interest_before = payment * left_months - balance

    r = annual_rate / MONTHS_PER_YEAR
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


def _check(principal: float, months: int) -> None:
    """【功能】入参兜底【使用方法】内部调用"""
    if principal <= 0:
        raise ValueError("本金必须大于 0")
    if months <= 0 or int(months) != months:
        raise ValueError("期数必须是正整数")
