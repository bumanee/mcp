"""SW 개발비 — 기능점수(FP) 간이법.

FP = Σ(수량 × 평균복잡도 가중치)
보정계수 = 규모 × 연계복잡성 × 성능 × 운영환경호환성 × 보안성
개발원가 = ROUND(ROUND(FP × FP단가) × 보정계수)
SW개발비 = 개발원가 + ROUND(개발원가 × 이윤율) + 직접경비
"""
from __future__ import annotations

import math

from ..schema import FPInput, FPLevels
from ..standards import Collector
from .rounding import won

FP_TYPES = ("ILF", "EIF", "EI", "EO", "EQ")
LEVEL_KEYS = ("link", "perf", "env", "sec")


def size_factor(fp: float, sa: dict) -> float:
    """가이드 표3-23: a×(ln FP − b)² + c, 500FP 미만 1.28·3,000FP 초과 1.153 고정."""
    if fp < sa["min_fp"]:
        return sa["below_min"]
    if fp > sa["max_fp"]:
        return sa["above_max"]
    return sa["a"] * (math.log(fp) - sa["b"]) ** 2 + sa["c"]


def productivity(fp: float, table: list[dict]) -> int:
    for row in table:
        if row["below"] is None or fp < row["below"]:
            return row["fp_per_mm"]
    return table[-1]["fp_per_mm"]


def direct_amount(direct: float, items) -> int:
    return won(sum(i.amount for i in items)) if items else won(direct)


def calc_fp(inp: FPInput, col: Collector) -> dict:
    std = col.std
    col.use("fp_unit_price", "fp_weights", "size_adjust", "productivity")
    w = std.fp_weights

    rows, by_type, by_sub = [], {t: 0.0 for t in FP_TYPES}, {}
    for f in inp.functions:
        fp = f.qty * w[f.type]
        rows.append({"sub": f.sub, "name": f.name, "type": f.type, "qty": f.qty, "weight": w[f.type], "fp": fp, "src": f.src})
        by_type[f.type] += fp
        by_sub[f.sub] = by_sub.get(f.sub, 0.0) + fp
    total_fp = sum(by_type.values())

    c_size = size_factor(total_fp, std.value("size_adjust"))
    factors = {"size": c_size}
    if inp.factor_override is not None:
        c_all = inp.factor_override
        col.warn(f"보정계수 단일값 {inp.factor_override} 사용 — 5개 계수별 수준·근거 없음(R09)")
    else:
        col.use("adjust_factors")
        levels = inp.levels
        if levels is None:
            levels = FPLevels()
            col.warn("보정계수 수준 미입력 — 미확정 상태로 중립 수준(연계3·성능3·운영환경2·보안2, 모두 1.00)을 임시 적용(R09)")
        af = std.adjust_factors
        c_all = c_size
        for k in LEVEL_KEYS:
            lv = getattr(levels, k)
            table = af[k]["levels"]
            if str(lv) not in table:
                raise ValueError(f"{af[k]['label']} 수준 {lv}은(는) 허용 범위({', '.join(table)}) 밖입니다")
            factors[k] = table[str(lv)]
            c_all *= table[str(lv)]

    unit_price = won(std.fp_unit_price * (1 + inp.price_adj))
    base_cost = won(total_fp * unit_price)
    dev_cost = won(base_cost * c_all)
    profit = won(dev_cost * inp.profit)
    direct = direct_amount(inp.direct, inp.direct_items)
    total = dev_cost + profit + direct

    pmax = std.value("profit_max")
    col.use("profit_max")
    if inp.profit > pmax:
        col.warn(f"이윤율 {inp.profit:.0%}가 상한 {pmax:.0%} 초과(R05)")

    prod = productivity(total_fp, std.value("productivity"))
    person_months = total_fp / prod if prod else 0
    return {
        "functions": rows,
        "fp_by_type": by_type,
        "fp_by_sub": by_sub,
        "total_fp": round(total_fp, 4),
        "factors": factors,
        "total_factor": round(c_all, 6),
        "unit_price": unit_price,
        "base_cost": base_cost,
        "dev_cost": dev_cost,
        "profit_rate": inp.profit,
        "profit": profit,
        "direct": direct,
        "total": total,
        "schedule_ref": {
            "productivity_fp_per_mm": prod,
            "person_months": round(person_months, 2),
            "staff": inp.staff,
            "months": round(person_months / inp.staff, 2),
        },
    }
