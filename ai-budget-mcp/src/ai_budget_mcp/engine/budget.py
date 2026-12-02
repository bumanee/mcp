"""예산 총괄 — 연차별 산정액·요구액.

비목별 금액은 원 단위로 산정한 뒤, 총괄표는 예산서 관행대로 비목마다 천원 반올림한다.
감리비 = ROUND(구축비(개발비+AI작업비+상용SW+HW, 천원) × 감리비율)
SW유지관리 = 하자보수 기간 경과 연차에 ROUND(SW개발비 × 요율[10 + 5×TMP/100 %])  (가이드: 요율제 대상은 SW개발비)
상용SW 유지관리 = ROUND(상용SW 도입비 × 등급별 요율[12~20%])
예산 요구액 = 산정액 합계(VAT 포함). 여유율은 두지 않는다(0.3.0 폐지)
"""
from __future__ import annotations

import math

from ..schema import FPLevels, Project
from ..standards import Collector
from .ai_work import calc_ai_work
from .factors import labels, unconfirmed_levels
from .fingerprint import fingerprint
from .fp import calc_fp
from .infra import size_infra
from .rounding import won

LINES = [
    ("dev", "SW 개발비(FP)"),
    ("ai_work", "AI 커스터마이징 작업비"),
    ("commercial_sw", "상용SW 도입비"),
    ("hardware", "HW 구매비"),
    ("audit", "감리비"),
    ("cloud", "클라우드 인프라 이용료"),
    ("inference", "AI 모델 이용료(추론)"),
    ("training", "AI 학습·튜닝 GPU"),
    ("maint", "SW 유지관리비"),
    ("cs_maint", "상용SW 유지관리비"),
]
BUILD_ONLY = {"dev", "ai_work", "commercial_sw", "hardware", "audit"}


def _k(x: int) -> int:
    return won(x / 1000)


def items_total(items) -> int:
    return sum(won(i.qty * i.price) for i in items)


def maint_rate(ops) -> float:
    """SW 유지관리 요율 — TMP가 있으면 10 + 5×TMP/100 (%)."""
    return 0.10 + 0.05 * ops.maint_tmp / 100 if ops.maint_tmp is not None else ops.maint


def cs_maint_rate(ops, col: Collector) -> float:
    if ops.cs_maint is not None:
        return ops.cs_maint
    return col.std.value("cs_maint_grades")[str(ops.cs_grade or 5)]


def build_budget(p: Project, col: Collector, with_range: bool = True) -> dict:
    info, ops = p.project, p.ops
    n = 1 + info.ops_years
    years = [info.build_year + i for i in range(n)]

    fp = calc_fp(p.fp, col)
    ai = calc_ai_work(p.ai_work, col)
    infra = size_infra(p.infra, col, n) if p.infra is not None else None
    cs_total = items_total(p.commercial_sw)
    hw_total = items_total(p.hardware)
    if p.commercial_sw and not all(i.quoted for i in p.commercial_sw):
        col.warn("가정값(견적 교체 필요): 상용SW 단가")
    if p.hardware and not all(i.quoted for i in p.hardware):
        col.warn("가정값(견적 교체 필요): HW 단가")
    col.use("maint_rate_range", "cs_maint_grades", "warranty_years")
    m_rate, c_rate = maint_rate(ops), cs_maint_rate(ops, col)
    lo, hi = col.std.value("maint_rate_range")
    if not lo <= m_rate <= hi:
        col.warn(f"SW 유지관리 요율 {m_rate:.1%}가 기준 {lo:.0%}~{hi:.0%} 밖(R15)")
    grades = col.std.value("cs_maint_grades").values()
    if p.commercial_sw and not min(grades) <= c_rate <= max(grades):
        col.warn(f"상용SW 유지관리 요율 {c_rate:.0%}가 등급별 요율 {min(grades):.0%}~{max(grades):.0%} 밖(R15)")
    maint_base = fp["total"] + (ai["total"] if ops.maint_include_ai_work else 0)
    if ops.maint_include_ai_work:
        col.warn("유지관리 요율 대상에 AI 작업비 포함 — 가이드 요율제 대상은 SW개발비(재산정가)이며, "
                 "AI 서비스 운영비는 이용료+투입공수 운영비로 산정(가이드 p.164)")

    # 원 단위 연차별 금액
    won_lines: dict[str, list[int]] = {k: [0] * n for k, _ in LINES}
    won_lines["dev"][0] = fp["total"]
    won_lines["ai_work"][0] = ai["total"]
    won_lines["commercial_sw"][0] = cs_total
    won_lines["hardware"][0] = hw_total
    if ops.audit_amount is not None:
        won_lines["audit"][0] = won(ops.audit_amount)
    else:
        won_lines["audit"][0] = won((fp["total"] + ai["total"] + cs_total + hw_total) * ops.audit)
        col.warn(f"감리비는 구축비의 {ops.audit:.0%} 가정값 — 감리대가는 SW사업 대가와 별개로 행안부 고시 기준으로 산정해 "
                 "ops.audit_amount로 넣으세요(가이드 부록 Q3)")
    valid_to = (col.std.raw.get("valid_to") or "")[:4]
    if valid_to.isdigit() and info.build_year > int(valid_to):
        col.warn(f"{col.std.year}년 적용 단가(임금·FP 단가)로 추정한 {info.build_year}년 예산입니다 — "
                 f"{info.build_year}년 적용 기준이 공표되면 갱신하세요")
    for i in range(n):
        if infra:
            y = infra["years"][i]
            won_lines["cloud"][i] = y["cloud"]
            won_lines["inference"][i] = y["inference"]
            won_lines["training"][i] = y["training"]
        if i > ops.warranty:
            won_lines["maint"][i] = won(maint_base * m_rate)
        if i > ops.cs_warranty:
            won_lines["cs_maint"][i] = won(cs_total * c_rate)

    # 합산 직전 안전 검사 — 음수·비유한 금액은 예산서로 내보내지 않는다
    for k, vals in won_lines.items():
        for i, v in enumerate(vals):
            if not math.isfinite(v) or v < 0:
                raise ValueError(f"비목 '{dict(LINES)[k]}' {years[i]}년 금액이 {v}원 — 입력 단가·수량·배수를 확인하세요")

    # 천원 총괄표 (엑셀 7_총괄과 같은 반올림 지점)
    est_k: dict[str, list[int]] = {}
    for k, _ in LINES:
        if k == "audit":
            continue
        est_k[k] = [_k(v) for v in won_lines[k]]
    build_k = sum(est_k[k][0] for k in ("dev", "ai_work", "commercial_sw", "hardware"))
    est_k["audit"] = [_k(won_lines["audit"][0]) if ops.audit_amount is not None else won(build_k * ops.audit)] + [0] * (n - 1)

    lines = []
    for k, label in LINES:
        if k == "hardware" and hw_total == 0:
            continue
        lines.append({"key": k, "label": label, "estimate_won": won_lines[k], "estimate_k": est_k[k],
                      "estimate_k_total": sum(est_k[k])})

    subtotal = [sum(l["estimate_k"][i] for l in lines) for i in range(n)]
    vat = [won(s * info.vat) for s in subtotal]
    estimate = [s + v for s, v in zip(subtotal, vat)]
    request = list(estimate)   # 예산 요구액 = 산정액(VAT 포함)

    for i in range(1, n):
        if estimate[i] == 0:
            col.warn(f"운영 {i}년차({years[i]}) 비용이 0원 — 운영·유지관리비 누락 여부 확인(R10)")
    if info.ops_years == 0:
        col.warn("운영 연차가 0 — 후년도 운영·유지관리 예산 공백(R10)")

    summary = {
        "unit": "천원",
        "years": years,
        "subtotal_ex_vat": subtotal,
        "vat": vat,
        "estimate": estimate,
        "estimate_total": sum(estimate),
        "request": request,
        "request_total": sum(request),
        "request_million": [won(r / 1000) for r in request] + [won(sum(request) / 1000)],
    }
    # 보정계수 미확정 — 근거 없는 계수를 수준 1(최저)·5(최고)로 바꿔 다시 계산한 범위를 함께 제시한다
    unc = unconfirmed_levels(p.fp) if with_range else []
    if unc:
        def _variant(level: int) -> dict:
            lv = (p.fp.levels or FPLevels()).model_copy(update={k: level for k in unc})
            q = p.model_copy(update={"fp": p.fp.model_copy(update={"levels": lv})})
            return build_budget(q, Collector(col.std), with_range=False)
        lo, hi = _variant(1), _variant(5)
        summary["request_total_range"] = {
            "min": lo["summary"]["request_total"], "max": hi["summary"]["request_total"],
            "unconfirmed": list(unc), "labels": labels(unc),
            "note": "보정계수 미확정 항목을 가이드 표3-24 수준 1~5로 바꿔 다시 계산한 범위입니다. 근거를 확정하면 사라집니다."}
        fp["dev_range"] = {"min": lo["fp"]["total"], "max": hi["fp"]["total"]}
        fp["unconfirmed_levels"] = list(unc)
        col.warn(f"보정계수 미확정({labels(unc)}) — 근거 없이 중립값(계수 1.00)을 임시 적용했습니다. 확정 전 SW 개발비 "
                 f"{lo['fp']['total']:,}~{hi['fp']['total']:,}원, {n}개년 예산 요구액 {lo['summary']['request_total']:,}~"
                 f"{hi['summary']['request_total']:,}천원. 계획서 근거를 fp.level_basis에 적거나 사용자에게 수준을 확인하세요"
                 "(중립값을 그대로 쓰려면 사용자 승인 후 '가정 승인: 사유'로 기록, R09)")

    return {"project": info.model_dump(), "summary": summary, "lines": lines,
            "rates": {"maint": m_rate, "maint_base": maint_base, "cs_maint": c_rate},
            "fp": fp, "ai_work": ai, "infra": infra,
            "commercial_sw_total": cs_total, "hardware_total": hw_total,
            "fingerprint": fingerprint(p, col.std.meta())}
