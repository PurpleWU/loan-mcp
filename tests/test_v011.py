"""针对 0.1.1 新增能力的测试：口径切换、真实成本、余额表、判例库。

基准数字全部来自可外部复算的公开案例，不是拍出来的期望值。
"""

import json

import pytest

from loan_mcp import calc, cases, tools


# ---------- 口径 ----------

def test_monthly_rate_nominal_is_div_12():
    assert calc.monthly_rate(0.06, "nominal") == pytest.approx(0.005)


def test_monthly_rate_effective_is_geometric():
    assert calc.monthly_rate(0.06, "effective") == pytest.approx(1.06 ** (1 / 12) - 1, rel=1e-12)


def test_monthly_rate_rejects_unknown_basis():
    with pytest.raises(ValueError):
        calc.monthly_rate(0.06, "apr")


def test_same_loan_two_bases_differ():
    """10万6%36期：名义 3042.19，复利 3035.00。两个数都写进文档当锚点。"""
    nom = calc.equal_installment(100000, 0.06, 36, "nominal")
    eff = calc.equal_installment(100000, 0.06, 36, "effective")
    assert nom["monthly_payment"] == pytest.approx(3042.19, abs=0.01)
    assert eff["monthly_payment"] == pytest.approx(3035.00, abs=0.01)


def test_annualize_simple_is_times_12():
    assert calc.annualize_simple(0.005) == pytest.approx(0.06)


# ---------- 真实成本 ----------

def test_case_001_lianzhong_haval():
    """联众优车·哈弗：车8万/首付1.5万/合同8.96万/月供2783/36期，另交2000 GPS。"""
    r = calc.true_cost(80000, 15000, 89600, 2783, 36, 2000)
    assert r["real_principal"] == pytest.approx(65000)
    assert r["inflated_amount"] == pytest.approx(24600)
    assert r["contract_apr"] == pytest.approx(7.66, abs=0.01)
    assert r["gap_pct"] > 25


def test_case_002_youxin_jaguar():
    r = calc.true_cost(234000, 25675, 270665, 6671.43, 48)
    assert r["real_principal"] == pytest.approx(208325)
    assert r["inflated_amount"] == pytest.approx(62340)
    assert r["contract_apr"] == pytest.approx(8.84, abs=0.01)
    assert r["real_cost_apr"] == pytest.approx(25.52, abs=0.01)


def test_case_003_guazi_matches_complainant():
    """瓜子案是口径试金石：投诉原文写合同标 21.65%、真实 IRR 25.2%。

    25.2 恰好等于单利口径（月利率×12），不是复利。这证明投诉方与销售方
    用的是两套口径，工具必须同时给两个数，否则永远说不清。
    """
    r = calc.true_cost(41300, 0, 44306.5, 1646.14, 36)
    assert r["contract_apr"] == pytest.approx(21.92, abs=0.01)
    assert r["real_cost_apr_simple"] == pytest.approx(25.19, abs=0.01)
    assert abs(r["real_cost_apr_simple"] - 25.2) < 0.02
    assert r["real_cost_apr"] > r["real_cost_apr_simple"]


def test_true_cost_rejects_down_payment_over_price():
    with pytest.raises(ValueError):
        calc.true_cost(50000, 50000, 50000, 1500, 36)


def test_true_cost_rejects_absurd_upfront():
    with pytest.raises(ValueError):
        calc.true_cost(80000, 15000, 89600, 2783, 36, 70000)


# ---------- 余额表 ----------

def test_balance_schedule_without_anchors_has_no_residual():
    r = calc.balance_schedule(100000, 0.06, 36, "nominal")
    assert r["monthly_payment"] == pytest.approx(3042.19, abs=0.01)
    assert r["underwater_from"] is None
    assert "residual" not in r["schedule"][0]
    assert len(r["schedule"]) == 36


def test_balance_schedule_step_and_final_zero():
    r = calc.balance_schedule(100000, 0.06, 36, "nominal", step=6)
    assert len(r["schedule"]) == 6
    assert r["schedule"][-1]["balance"] == pytest.approx(0, abs=0.01)


def test_balance_schedule_with_anchors_flags_interpolation():
    anchors = [{"month": 0, "value": 120000}, {"month": 36, "value": 60000}]
    r = calc.balance_schedule(100000, 0.06, 36, "nominal", anchors, step=12)
    first = r["schedule"][0]
    assert first["interpolated"] is True
    assert "预测" in r["residual_note"]
    # 锚点是用户给的，工具不得自行生成残值
    assert first["residual"] == pytest.approx(100000, abs=1)


def test_balance_schedule_zero_residual_creates_underwater():
    anchors = [{"month": 0, "value": 0}, {"month": 36, "value": 0}]
    r = calc.balance_schedule(100000, 0.06, 36, "nominal", anchors, step=1)
    assert r["underwater_from"] == 1


def test_balance_schedule_rejects_single_anchor():
    with pytest.raises(ValueError):
        calc.balance_schedule(100000, 0.06, 36, "nominal", [{"month": 0, "value": 1}])


# ---------- 判例库 ----------

def test_cases_library_nonempty():
    assert cases.count() >= 15


def test_cases_lookup_by_keyword():
    r = cases.lookup(keyword="领克")
    assert r["matched"] >= 1
    assert all("领克" in c["title"] or "领克" in (c["claim"] or "") for c in r["cases"])


def test_cases_lookup_gap_filter_excludes_uncomputed():
    r = cases.lookup(min_gap_pct=20, limit=50)
    assert r["matched"] >= 2
    for c in r["cases"]:
        assert c["computed"]["gap_pct"] >= 20


def test_cases_lookup_respects_limit():
    assert cases.lookup(limit=2)["returned"] == 2


def test_cases_every_entry_has_source_url():
    data = json.loads((cases._DATA).read_text(encoding="utf-8"))
    for c in data["cases"]:
        assert c["source_url"].startswith("http"), c["id"]
        assert c["claim"], c["id"]


def test_cases_no_manual_computed_fields():
    """产物必须声明由脚本生成，防止有人手改数字。"""
    data = json.loads(cases._DATA.read_text(encoding="utf-8"))
    assert data["generated_by"] == "tools/build_cases.py"


def test_cases_partial_entries_declare_missing():
    data = json.loads(cases._DATA.read_text(encoding="utf-8"))
    for c in data["cases"]:
        if c["calculated_scope"] != "full":
            assert isinstance(c["missing"], list)


# ---------- 工具层 ----------

def test_tool_loan_payment_basis_roundtrip():
    nom = tools.call_tool("loan_payment", {"principal": 100000, "annual_rate": 6, "months": 36})
    eff = tools.call_tool(
        "loan_payment", {"principal": 100000, "annual_rate": 6, "months": 36, "rate_basis": "effective"}
    )
    assert nom["rate_basis"] == "nominal"
    assert eff["rate_basis"] == "effective"
    assert nom["monthly_payment"] > eff["monthly_payment"]


def test_tool_rejects_bad_basis():
    with pytest.raises(ValueError):
        tools.call_tool("loan_payment", {"principal": 1, "annual_rate": 6, "months": 1, "rate_basis": "x"})


def test_tool_true_apr_returns_both_bases():
    r = tools.call_tool("true_apr", {"principal": 100000, "months": 36, "monthly_fee_rate": 0.5})
    assert r["apr_percent"] == pytest.approx(11.66, abs=0.01)
    assert r["apr_percent_simple"] == pytest.approx(11.08, abs=0.01)


def test_tool_true_cost_via_dispatch():
    r = tools.call_tool(
        "true_cost",
        {
            "car_price": 80000,
            "down_payment": 15000,
            "contract_amount": 89600,
            "monthly_payment": 2783,
            "months": 36,
        },
    )
    assert r["inflated_amount"] == pytest.approx(24600)


def test_tool_balance_schedule_via_dispatch():
    r = tools.call_tool(
        "balance_schedule", {"principal": 100000, "annual_rate": 6, "months": 36, "step": 12}
    )
    assert len(r["schedule"]) == 3


def test_tool_case_lookup_via_dispatch():
    r = tools.call_tool("case_lookup", {"keyword": "瓜子"})
    assert r["matched"] >= 1


def test_all_tools_have_valid_schema():
    schemas = tools.tool_schemas()
    names = {s["name"] for s in schemas}
    assert {"loan_payment", "true_apr", "prepay_saving", "loan_limits"} <= names
    assert {"true_cost", "balance_schedule", "case_lookup"} <= names
    for s in schemas:
        assert s["description"].strip()
        assert s["inputSchema"]["type"] == "object"


def test_prepay_and_limits_accept_basis():
    for tool, args in (
        (
            "prepay_saving",
            {"principal": 100000, "annual_rate": 6, "months": 36, "paid_months": 12, "prepay_amount": 30000},
        ),
        ("loan_limits", {"monthly_income": 10000, "annual_rate": 6, "months": 36}),
    ):
        a = tools.call_tool(tool, dict(args))
        b = tools.call_tool(tool, {**args, "rate_basis": "effective"})
        assert a["rate_basis"] == "nominal"
        assert b["rate_basis"] == "effective"
