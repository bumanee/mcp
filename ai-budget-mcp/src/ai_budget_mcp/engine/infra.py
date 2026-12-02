"""인프라(클라우드) 규모 산정과 AI 이용료.

동시사용자 = ROUNDUP(총이용자 × 동시사용률), 피크TPS = 동시사용자 × 1인당 초당요청
WAS 대수 = MAX(이중화, ROUNDUP(피크TPS × (1+용량 마진) ÷ 1대 처리량))
DB 용량 = ROUNDUP(원천GB × (1+오버헤드) × (1+용량 마진)), 저장·전송은 연 증가율 복리
API 이용료 = ROUND(입력토큰/1e6 × 입력단가 + 출력토큰/1e6 × 출력단가) × 연차 배수
자체GPU 장수 = MAX(최소, ROUNDUP(피크호출/초 × 환산토큰 × (1+용량 마진) ÷ GPU 처리량))
"""
from __future__ import annotations

from ..schema import InfraInput, Resource
from ..standards import Collector
from .rounding import won, xroundup

SENSITIVITY_MULTS = (0.5, 1, 2, 5, 10, 20)


def per_year(values: list[float], n: int) -> list[float]:
    """연차별 배열을 n개로 맞춘다(모자라면 마지막 값 반복)."""
    if not values:
        return [0.0] * n
    return [values[i] if i < len(values) else values[-1] for i in range(n)]


def resolve_prices(inp: InfraInput, col: Collector) -> tuple[dict[str, float], list[str]]:
    defaults = {k: v["value"] for k, v in col.std.assumptions["prices"].items()}
    unknown = sorted(set(inp.prices) - set(defaults))
    if unknown:
        raise ValueError(f"알 수 없는 단가 키: {unknown}. 사용 가능: {sorted(defaults)}")
    prices = {**defaults, **inp.prices}
    unreplaced = [k for k in defaults if prices[k] == defaults[k]]
    return prices, unreplaced


def resolve_mode(ai) -> tuple[str, str]:
    """LLM 운영방식 결정 — mode가 auto면 운영망으로 정한다(폐쇄망은 외부 API를 쓸 수 없음)."""
    if ai.mode != "auto":
        basis = f"입력값 {ai.mode}"
        if ai.network == "폐쇄망" and ai.mode == "API":
            basis += " — 운영망이 폐쇄망인데 외부 API로 지정됨(확인 필요)"
        return ai.mode, basis
    if ai.network == "폐쇄망":
        return "자체GPU", "자동: 폐쇄망 → 외부 API 불가, 자체 GPU 운영"
    if ai.network == "인터넷":
        return "API", "자동: 인터넷 연결 → 토큰 과금 API(자체 GPU 비용은 api_vs_gpu 참조)"
    return "API", "자동: 운영망 미입력 → API로 가정(폐쇄망이면 자체 GPU로 바뀜, 확인 필요)"


def default_resources(col: Collector) -> list[Resource]:
    return [Resource(**r) for r in col.std.assumptions["resources"]]


def usage_days(ai, mode: str, col: Collector | None = None) -> tuple[float, float]:
    """(1인당 일 질의 수, 연간 이용 일수). 기본값을 두지 않는다(R-7) — 금액을 크게 흔드는 값이라 추정하지 않는다.
    질의 사용자가 있는데 비어 있으면 계산을 거부하고, 이용 일수가 피크 환산에만 쓰이는 경우(검토 전용)는 250일로 두고 경고한다."""
    if ai.query_users and (ai.query_daily is None or ai.active_days is None):
        raise ValueError("AI 질의 사용자가 있으면 1인당 일 질의 수(query_daily)와 연간 이용 일수(active_days)를 "
                         "계획서 또는 사용자 확인값으로 넣어야 합니다(기본값 없음)")
    days = ai.active_days
    if days is None:
        days = 250
        if col is not None and mode != "API" and ai.review_cases:
            col.warn("연간 이용 일수(active_days) 미입력 — 자체GPU 피크 환산에 250일 가정. 시즌제면 실제 운영 일수를 넣으세요")
    return ai.query_daily or 0, days


def gpu_months(ai, col: Collector | None = None) -> int:
    """자체GPU 연간 임차 개월 — 상시 12, 기간 gpu_months."""
    if ai.gpu_operation == "기간":
        if not ai.gpu_months:
            raise ValueError("GPU 기간 임차(gpu_operation='기간')면 연간 임차 개월(gpu_months)이 필요합니다")
        return ai.gpu_months
    if ai.gpu_operation is None and col is not None:
        col.warn("자체GPU 가동 방식(gpu_operation) 미입력 — 상시 임차(12개월)로 계산. 시즌제면 '기간'과 gpu_months를 넣으세요")
    return 12


def _gpu_count(peak_cps: float, tok: float, margin: float, ai) -> int:
    return int(max(ai.gpu_min, xroundup(peak_cps * tok * (1 + margin) / ai.gpu_tps)))


def size_infra(inp: InfraInput, col: Collector, n_years: int = 3) -> dict:
    prices, unreplaced = resolve_prices(inp, col)
    if unreplaced:
        col.warn("가정값(견적 교체 필요): " + ", ".join(col.std.assumptions["prices"][k]["label"] for k in unreplaced))

    # 가. 트래픽
    users = sum(inp.users.values())
    if users == 0:
        col.warn("이용자 수가 0입니다 — infra.users에 이용자 그룹별 인원을 입력하세요")
    conc = int(xroundup(users * inp.concurrency))
    tps = conc * inp.req_per_user
    was = int(max(inp.ha_min, xroundup(tps * (1 + inp.margin) / inp.tps_per_instance)))
    d = inp.data
    db_gb = int(xroundup(d.source_gb * (1 + d.overhead) * (1 + inp.margin)))
    backup_gb = db_gb * d.backup_mult
    traffic = {"users": users, "concurrent_users": conc, "peak_tps": round(tps, 4), "was_count": was,
               "db_storage_gb": db_gb, "backup_gb": backup_gb}

    # 나. AI 이용량 (배수 1.0 기준)
    ai = inp.ai_usage
    mode, mode_basis = resolve_mode(ai)
    if "확인 필요" in mode_basis:
        col.warn(f"LLM 운영방식 {mode_basis}")
    q_daily, days = usage_days(ai, mode, col)
    g_months = gpu_months(ai, col if mode != "API" else None)
    rv_calls = ai.review_cases * ai.review_calls
    q_calls = ai.query_users * q_daily * days
    calls = rv_calls + q_calls
    tok_in = rv_calls * ai.review_in + q_calls * ai.query_in
    tok_out = rv_calls * ai.review_out + q_calls * ai.query_out
    api_year = won(tok_in / 1e6 * prices["token_in"] + tok_out / 1e6 * prices["token_out"])
    peak_cps = calls / days / 8 / 3600 * ai.peak
    tok_per_call = (tok_out + tok_in * ai.prefill_weight) / calls if calls else 0
    gpus = _gpu_count(peak_cps, tok_per_call, inp.margin, ai)
    gpu_year = gpus * prices["gpu_hour"] * ai.gpu_hours_month * g_months
    usage = {"review_calls": rv_calls, "query_calls": q_calls, "tokens_in": tok_in, "tokens_out": tok_out,
             "api_cost_year": api_year, "peak_calls_per_sec": round(peak_cps, 6),
             "tokens_per_call_equiv": round(tok_per_call, 2), "gpu_count": gpus,
             "gpu_cost_year": won(gpu_year), "mode": mode, "mode_basis": mode_basis,
             "network": ai.network, "active_days": days, "query_daily": q_daily,
             "gpu_operation": ai.gpu_operation or "상시", "gpu_months": g_months}

    # 다. 자원 목록 (월)
    qty_refs = {"was_count": was, "ha_min": inp.ha_min, "db_storage_gb_ha": db_gb * inp.ha_min,
                "backup_gb": backup_gb, "object_gb": d.object_gb, "egress_gb": d.egress_gb}
    resources = inp.resources if inp.resources is not None else default_resources(col)
    rows, m_fix, m_grow = [], 0, 0
    for r in resources:
        q = qty_refs[r.qty] if isinstance(r.qty, str) else r.qty
        if r.price is not None:
            p = r.price
        elif r.price_key in prices:
            p = prices[r.price_key]
        else:
            raise ValueError(f"자원 '{r.name}': 알 수 없는 price_key '{r.price_key}'")
        monthly = won(q * p)
        rows.append({"name": r.name, "spec": r.spec, "qty": q, "unit": r.unit, "unit_price": p,
                     "monthly": monthly, "grows": r.grows, "basis": r.basis})
        if r.grows:
            m_grow += monthly
        else:
            m_fix += monthly

    # 라. 연차별
    months = [inp.build_months] + [12] * (n_years - 1)
    mult = per_year(ai.usage_mult, n_years)
    train_h = per_year(ai.train_hours, n_years)
    years, g = [], 1.0
    for i in range(n_years):
        if i > 0:
            g = g * (1 + d.growth)
        cloud = won((m_fix + m_grow * g) * months[i])
        # 자체GPU도 연차별 이용량 배수로 피크 호출 → 장수를 다시 계산한다(민감도 표와 같은 산식)
        gpu_n = _gpu_count(peak_cps * mult[i], tok_per_call, inp.margin, ai)
        if mode == "API":
            infer = won(api_year * mult[i])
        else:
            infer = won(gpu_n * prices["gpu_hour"] * ai.gpu_hours_month * min(months[i], g_months))
        train = won(train_h[i] * prices["gpu_hour"])
        years.append({"index": i, "months": months[i], "growth_factor": round(g, 6), "usage_mult": mult[i],
                      "train_hours": train_h[i], "gpu_count": gpu_n if mode != "API" else None,
                      "cloud": cloud, "inference": infer, "training": train})

    sensitivity = []
    for m in SENSITIVITY_MULTS:
        api_c = api_year * m
        n_gpu = _gpu_count(peak_cps * m, tok_per_call, inp.margin, ai)
        gpu_c = n_gpu * prices["gpu_hour"] * ai.gpu_hours_month * g_months
        sensitivity.append({"usage_mult": m, "api": won(api_c), "gpu_count": n_gpu, "gpu": won(gpu_c),
                            "cheaper": "API" if api_c <= gpu_c else "자체GPU"})

    return {
        "traffic": traffic,
        "ai_usage": usage,
        "resources": rows,
        "monthly_fixed": m_fix,
        "monthly_growing": m_grow,
        "monthly_total": m_fix + m_grow,
        "years": years,
        "api_vs_gpu": sensitivity,
        "prices": prices,
        "unreplaced_prices": unreplaced,
    }
