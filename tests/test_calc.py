"""计算层单测：等额本息 / 等额本金 / IRR / 提前还款 / 可贷额度。

基准值来自手算与业界常数对照：
  10 万 6% 36 期等额本息月供 3042.19；月费率 0.5% 的真实年化在 11.6% 附近。
"""

from __future__ import annotations

import pytest

from loan_mcp.calc import (
    annualize,
    borrowing_capacity,
    equal_installment,
    equal_principal,
    flat_to_apr,
    irr_monthly,
    prepayment_saving,
    remaining_balance,
)


# ---------- 等额本息 ----------

def test_equal_installment_benchmark():
    """10 万 / 年化 6% / 36 期：月供 3042.19，总利息约 9519。"""
    r = equal_installment(100000, 0.06, 36)
    assert r["monthly_payment"] == pytest.approx(3042.19, abs=0.02)
    assert r["total_payment"] == pytest.approx(109518.97, abs=0.5)
    assert r["total_interest"] == pytest.approx(9518.97, abs=0.5)


def test_equal_installment_zero_rate():
    """零利率时月供就是本金均摊。"""
    r = equal_installment(36000, 0.0, 36)
    assert r["monthly_payment"] == pytest.approx(1000.0)
    assert r["total_interest"] == 0


def test_equal_installment_rejects_bad_input():
    with pytest.raises(ValueError):
        equal_installment(-1, 0.06, 36)
    with pytest.raises(ValueError):
        equal_installment(100000, 0.06, 0)
    with pytest.raises(ValueError):
        equal_installment(100000, 0.06, 36.5)


# ---------- 等额本金 ----------

def test_equal_principal_benchmark():
    """10 万 / 6% / 36 期：首月 3277.78，末月 2791.67，总利息 9250。"""
    r = equal_principal(100000, 0.06, 36)
    assert r["first_payment"] == pytest.approx(3277.78, abs=0.02)
    assert r["last_payment"] == pytest.approx(2791.67, abs=0.02)
    assert r["total_interest"] == pytest.approx(9250.0, abs=1.0)


def test_equal_principal_saves_interest_vs_installment():
    """同等条件下等额本金总利息必须更少，这是还款方式的定义决定的。"""
    a = equal_installment(100000, 0.06, 36)["total_interest"]
    b = equal_principal(100000, 0.06, 36)["total_interest"]
    assert b < a


# ---------- IRR 与真实年化 ----------

def test_irr_recovers_known_rate():
    """用 6% 年化的月供反算 IRR，应回到 0.5%/月。"""
    payment = equal_installment(100000, 0.06, 36)["monthly_payment"]
    monthly = irr_monthly([-100000] + [payment] * 36)
    assert monthly == pytest.approx(0.005, abs=1e-4)


def test_annualize_uses_compounding():
    """年化用复利不是乘 12。"""
    assert annualize(0.005) == pytest.approx(0.0617, abs=1e-3)
    assert annualize(0.005) > 0.005 * 12


def test_flat_to_apr_is_benchmark():
    """月费率 0.5% / 36 期：名义 6%，真实年化 11.66%。"""
    r = flat_to_apr(100000, 36, 0.005)
    assert r["monthly_payment"] == pytest.approx(3277.78, abs=0.02)
    assert r["total_fee"] == pytest.approx(18000.0)
    assert r["apr_percent"] == pytest.approx(11.66, abs=0.05)


def test_flat_to_apr_longer_term():
    """期限拉长后真实年化仍在 11%–12% 区间，不会掉到名义的 6%。"""
    r = flat_to_apr(100000, 60, 0.005)
    assert 11.0 < r["apr_percent"] < 12.0


def test_irr_rejects_bad_cashflows():
    with pytest.raises(ValueError):
        irr_monthly([-100000])                 # 只有一期
    with pytest.raises(ValueError):
        irr_monthly([100000, -5000])           # 第 0 期不是放款


# ---------- 剩余本金与提前还款 ----------

def test_remaining_balance_endpoints():
    assert remaining_balance(100000, 0.06, 36, 0) == pytest.approx(100000)
    assert remaining_balance(100000, 0.06, 36, 36) == pytest.approx(0, abs=1.0)


def test_remaining_balance_benchmark():
    """还满 12 期后剩余本金约 6.86 万（36 期等额本息前期利息占比高）。"""
    assert remaining_balance(100000, 0.06, 36, 12) == pytest.approx(68640.66, abs=1.0)


def test_prepayment_saving_benchmark():
    r = prepayment_saving(100000, 0.06, 36, 12, 30000)
    assert r["remaining_before"] == pytest.approx(68640.66, abs=1.0)
    assert r["saving"] > 0
    assert r["months_saved"] > 0
    # 省下的利息不可能超过提前还进去的本金
    assert r["saving"] < 30000


def test_prepayment_rejects_overpay():
    with pytest.raises(ValueError):
        prepayment_saving(100000, 0.06, 36, 12, 999999)


def test_prepayment_rejects_finished_loan():
    with pytest.raises(ValueError):
        prepayment_saving(100000, 0.06, 36, 36, 1000)


# ---------- 可贷额度（正向公式反过来用） ----------

def test_borrowing_capacity_inverts_payment():
    """先算月供再反推本金，应该回到 10 万——两个方向互为验证。"""
    payment = equal_installment(100000, 0.06, 36)["monthly_payment"]
    r = borrowing_capacity(payment, 0.06, 36)
    assert r["principal"] == pytest.approx(100000, abs=1.0)


def test_borrowing_capacity_zero_rate():
    r = borrowing_capacity(1000, 0.0, 12)
    assert r["principal"] == pytest.approx(12000)
    assert r["total_interest"] == 0


def test_borrowing_capacity_rejects_bad_input():
    with pytest.raises(ValueError):
        borrowing_capacity(0, 0.06, 36)
    with pytest.raises(ValueError):
        borrowing_capacity(3000, 0.06, 0)


# ---------- 更多边界 ----------

def test_irr_rejects_mixed_cashflow():
    """本工具只处理「先放款后还款」，中途出现负数直接拒。"""
    with pytest.raises(ValueError):
        irr_monthly([-100000, 5000, -1000, 5000])


def test_irr_without_solution():
    """还款是本金 100 倍，在 (-100%, 100%) 区间内 NPV 不跨零，抛错。"""
    with pytest.raises(ValueError):
        irr_monthly([-1, 100])


def test_remaining_balance_rejects_paid_out_of_range():
    with pytest.raises(ValueError):
        remaining_balance(100000, 0.06, 36, 37)


def test_remaining_balance_zero_rate():
    assert remaining_balance(12000, 0.0, 12, 6) == pytest.approx(6000)


def test_prepayment_zero_rate_only_shortens():
    """零利率时没有利息可省，价值只体现在缩短期数上。"""
    r = prepayment_saving(12000, 0.0, 12, 6, 3000)
    assert r["saving"] == 0
    assert r["months_saved"] == pytest.approx(3.0)


def test_prepayment_rejects_zero_amount():
    with pytest.raises(ValueError):
        prepayment_saving(100000, 0.06, 36, 12, 0)
