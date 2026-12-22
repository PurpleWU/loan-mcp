"""判例库检索。

判例数据来自 data/cases.source.json，由 tools/build_cases.py 复算后生成
cases.json 打在包内。本模块只做读取与筛选，不产生任何新数字。
"""

from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path

_DATA = Path(__file__).with_name("cases.json")

_BRIEF_FIELDS = (
    "contract_apr",
    "contract_apr_simple",
    "real_cost_apr",
    "real_cost_apr_simple",
    "gap_pct",
    "inflated_amount",
    "overpay_total",
)


@lru_cache(maxsize=1)
def _load() -> dict:
    return json.loads(_DATA.read_text(encoding="utf-8"))


def count() -> int:
    return _load()["count"]


def _haystack(case: dict) -> str:
    parts = [
        case.get("id", ""),
        case.get("title", ""),
        case.get("source_name", ""),
        case.get("claim", ""),
        " ".join((case.get("fee_items") or {}).keys()),
    ]
    return " ".join(parts).lower()


def _brief(case: dict) -> dict:
    computed = case.get("computed") or {}
    return {
        "id": case["id"],
        "title": case["title"],
        "source": {
            "name": case.get("source_name"),
            "url": case.get("source_url"),
            "date": case.get("source_date"),
        },
        "claim": case.get("claim"),
        "quoted_rate_pct": case.get("quoted_rate_pct"),
        "computed": {k: computed[k] for k in _BRIEF_FIELDS if k in computed},
        "calculated_scope": case.get("calculated_scope"),
        "data_quality": case.get("data_quality"),
        "missing": case.get("missing") or [],
    }


def lookup(keyword: str = "", min_gap_pct: float | None = None, limit: int = 5) -> dict:
    """按关键词 / 最小差额检索判例。

    keyword      匹配标题、机构名、投诉主张与费用名目
    min_gap_pct  只返回 gap_pct 不低于该值的案例（无 gap 的案例会被排除）
    limit        返回条数上限
    """
    if limit <= 0:
        raise ValueError("limit 必须大于 0")
    data = _load()
    kw = (keyword or "").strip().lower()

    hits = []
    for case in data["cases"]:
        if kw and kw not in _haystack(case):
            continue
        gap = (case.get("computed") or {}).get("gap_pct")
        if min_gap_pct is not None:
            if gap is None or gap < min_gap_pct:
                continue
        hits.append(case)

    hits.sort(key=lambda c: (c.get("computed") or {}).get("gap_pct") or -1, reverse=True)
    total = len(hits)
    shown = hits[:limit]
    return {
        "query": {"keyword": keyword, "min_gap_pct": min_gap_pct, "limit": limit},
        "matched": total,
        "returned": len(shown),
        "library_total": data["count"],
        "notice": (
            "computed 字段是按本包口径对公开案例参数的重算结果，不是机构或法院认定结论；"
            "data_quality=incomplete/approx_payment 表示原文缺项或为近似值，引用时须一并说明。"
            "missing 列出的字段原文未提供，工具未做任何补全。"
        ),
        "cases": [_brief(c) for c in shown],
    }
