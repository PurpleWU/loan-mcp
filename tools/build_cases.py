"""从 data/cases.source.json 生成 src/loan_mcp/cases.json。

规则：
  1. 本脚本只做「参数 → 计算结果」的确定性推导，不引入任何外部数据。
  2. 缺参数的案例不做任何补全，只标注能算到哪一步。
  3. 重复案例（duplicate_of_XXX）保留在源文件里但不进入产物，仅用于审计。

运行：
    python -m tools.build_cases          # 在仓库根目录执行
    python tools/build_cases.py          # 或直接执行
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from loan_mcp import calc  # noqa: E402

SRC = ROOT / "data" / "cases.source.json"
DST = ROOT / "src" / "loan_mcp" / "cases.json"


def _f(v):
    return None if v is None else float(v)


def compute(case: dict) -> dict:
    """按可得参数分层计算，算不出的部分显式记为 None 并说明原因。"""
    car_price = _f(case.get("car_price"))
    down = _f(case.get("down_payment"))
    contract = _f(case.get("contract_amount"))
    pmt = _f(case.get("monthly_payment"))
    months = case.get("months")
    upfront = _f(case.get("upfront_paid")) or 0.0

    out: dict = {"computed": {}, "calculated_scope": None, "missing": []}

    has_deal = all(v is not None for v in (car_price, down, contract, pmt)) and months
    has_contract = contract is not None and pmt is not None and months

    # 路径一：车价、首付、合同额、月供全有 → 完整拆解
    if has_deal:
        res = calc.true_cost(car_price, down, contract, pmt, months, upfront)
        out["computed"] = {
            k: res[k]
            for k in (
                "real_principal",
                "inflated_amount",
                "net_received",
                "total_paid",
                "contract_apr",
                "contract_apr_simple",
                "real_cost_apr",
                "real_cost_apr_simple",
                "gap_pct",
                "fair_payment",
                "overpay_total",
            )
        }
        if case.get("quoted_rate_pct") is not None:
            out["computed"]["quoted_rate_pct"] = case["quoted_rate_pct"]
            out["computed"]["contract_apr_vs_quoted_pct"] = round(
                res["contract_apr"] - float(case["quoted_rate_pct"]), 2
            )
        out["calculated_scope"] = "full"
        return out

    # 路径二：只有合同额、月供、期数 → 只能算合同口径与净到手口径
    if has_contract:
        c_rate = calc.irr_monthly([-contract] + [pmt] * months)
        out["computed"]["contract_apr"] = round(calc.annualize(c_rate) * 100, 2)
        out["computed"]["contract_apr_simple"] = round(calc.annualize_simple(c_rate) * 100, 2)
        out["computed"]["total_paid"] = round(pmt * months + upfront, 2)
        if upfront > 0 and contract - upfront > 0:
            net = contract - upfront
            n_rate = calc.irr_monthly([-net] + [pmt] * months)
            out["computed"]["net_received"] = round(net, 2)
            out["computed"]["real_cost_apr"] = round(calc.annualize(n_rate) * 100, 2)
            out["computed"]["real_cost_apr_simple"] = round(calc.annualize_simple(n_rate) * 100, 2)
            out["computed"]["gap_pct"] = round((calc.annualize(n_rate) - calc.annualize(c_rate)) * 100, 2)
        out["calculated_scope"] = "contract_only"
        for name, val in (("car_price", car_price), ("down_payment", down)):
            if val is None:
                out["missing"].append(name)
        out["missing"].append("真实应贷本金（原文未给出车价与首付，故不给 inflated_amount）")
        return out

    # 路径三：参数不足以计算 → 只保留事实与主张
    out["calculated_scope"] = "none"
    for name, val in (
        ("car_price", car_price),
        ("down_payment", down),
        ("contract_amount", contract),
        ("monthly_payment", pmt),
        ("months", months),
    ):
        if val is None:
            out["missing"].append(name)
    return out


def build() -> list[dict]:
    raw = json.loads(SRC.read_text(encoding="utf-8"))
    built = []
    for case in raw["cases"]:
        quality = case.get("data_quality", "")
        if quality.startswith("duplicate_of_"):
            continue
        item = {k: v for k, v in case.items() if k != "data_quality"}
        item["data_quality"] = quality
        item.update(compute(case))
        built.append(item)
    return built


def main() -> None:
    cases = build()
    payload = {
        "schema_version": 1,
        "generated_from": "data/cases.source.json",
        "generated_by": "tools/build_cases.py",
        "notice": (
            "本文件由脚本生成，请勿手改。判例参数来自公开报道与投诉平台的原文，"
            "computed 字段是按本包计算口径复算的结果，可重跑脚本核对。"
            "scope=none 的条目表示原文参数不足以复算，仅作定性参考。"
        ),
        "count": len(cases),
        "cases": cases,
    }
    DST.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    scopes: dict[str, int] = {}
    for c in cases:
        scopes[c["calculated_scope"]] = scopes.get(c["calculated_scope"], 0) + 1
    print(f"wrote {DST}")
    print(f"cases={len(cases)}  scope={scopes}")
    for c in cases:
        g = c["computed"].get("gap_pct")
        extra = f"gap={g}pct" if g is not None else "-"
        print(f"  {c['id']} {c['calculated_scope']:<14} {extra}")


if __name__ == "__main__":
    main()
