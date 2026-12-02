"""AI 커스터마이징 작업비 — 투입인력 방식.

직접인건비 = Σ ROUND(M/M × 적용 월임금),  적용 월임금 = ROUND(공표 월임금 × (1+보정) × (1+추가보정))
제경비 = ROUND(직접인건비 × 제경비율),  기술료 = ROUND((직접인건비+제경비) × 기술료율)
AI작업비 = 직접인건비 + 제경비 + 기술료 + 직접경비
"""
from __future__ import annotations

from ..schema import AIWorkInput
from ..standards import Collector
from .fp import direct_amount
from .rounding import won

STAGES = ("요구분석", "설계", "데이터구축", "모델구현·학습", "검증·안정화")


def _norm(job: str) -> str:
    return "".join(ch for ch in job if ch not in " /·・")


def canonical_job(job: str, jobs, meta: dict | None = None) -> str | None:
    """'IT 아키텍트'·'UI/UX 기획/개발자'처럼 띄어쓰기·구분자만 다른 표기를 공표 직무명으로 맞춘다.
    meta(공표표)가 있으면 '포함직무'(예: 인공지능SW개발자 → 응용SW개발자)도 해당 직무로 맞춘다."""
    if job in jobs:
        return job
    n = _norm(job)
    hit = next((j for j in jobs if _norm(j) == n), None)
    if hit or not meta:
        return hit
    return next((j for j, m in meta.items() if j in jobs and any(_norm(a) == n for a in m.get("includes", []))), None)


def suggest_job(job: str, meta: dict) -> str:
    """비공표 직무명에 대해 공표표 '포함직무'를 근거로 대체 직무를 제안한다."""
    n = _norm(job)
    roles = ("개발자", "기획자", "아키텍트", "엔지니어", "관리자", "운용자", "컨설턴트", "전문가")
    for j, m in meta.items():
        for a in m.get("includes", []):
            na = _norm(a)
            role = next((r for r in roles if na.endswith(r)), None)
            core = na[: -len(role)] if role else na
            if role and role in n and core and core in n:
                return f"{j}(공표 포함직무: {', '.join(m['includes'])})"
    if "AI" in job.upper() and "개발" in job:
        return "응용SW개발자(공표 포함직무: 빅데이터개발자, 인공지능SW개발자)"
    return "공표 17개 직무 중 업무가 맞는 직무"


def applied_wages(inp: AIWorkInput, col: Collector) -> dict[str, int]:
    return {j: won(m * (1 + inp.wage_adj) * (1 + inp.wage_adj2)) for j, m in col.std.jobs.items()}


def calc_ai_work(inp: AIWorkInput, col: Collector) -> dict:
    std = col.std
    col.use("wages", "workdays_per_month", "overhead_range", "techfee_range")
    wages = applied_wages(inp, col)
    days = std.value("workdays_per_month")

    meta = std.job_meta
    unknown = sorted({t.job for t in inp.tasks if canonical_job(t.job, wages, meta) is None})
    if unknown:
        hint = "; ".join(f"{u} → {suggest_job(u, meta)}" for u in unknown)
        raise ValueError(f"KOSA 공표 직무가 아닙니다: {hint}. 사용 가능 직무: {list(wages)} (R06)")

    rows, labor, total_mm = [], 0, 0.0
    by_stage = {s: {"mm": 0.0, "labor": 0} for s in STAGES}
    by_kind: dict[str, dict] = {}
    for t in inp.tasks:
        job = canonical_job(t.job, wages, meta)
        if job != t.job and _norm(job) != _norm(t.job):
            col.warn(f"직무 '{t.job}'을(를) 공표 포함직무 기준으로 '{job}' 임금 적용")
        wage = wages[job]
        lab = won(t.mm * wage)
        rows.append({"name": t.name, "kind": t.kind, "stage": t.stage, "job": job, "mm": t.mm,
                     "monthly_wage": wage, "daily_wage_ref": won(wage / days), "labor": lab})
        labor += lab
        total_mm += t.mm
        by_stage[t.stage]["mm"] += t.mm
        by_stage[t.stage]["labor"] += lab
        k = by_kind.setdefault(t.kind, {"mm": 0.0, "labor": 0})
        k["mm"] += t.mm
        k["labor"] += lab

    overhead = won(labor * inp.overhead)
    techfee = won((labor + overhead) * inp.techfee)
    direct = direct_amount(inp.direct, inp.direct_items)
    total = labor + overhead + techfee + direct

    lo, hi = std.value("overhead_range")
    if not lo <= inp.overhead <= hi:
        col.warn(f"제경비율 {inp.overhead:.0%}가 기준 {lo:.0%}~{hi:.0%} 밖(R03)")
    lo, hi = std.value("techfee_range")
    if not lo <= inp.techfee <= hi:
        col.warn(f"기술료율 {inp.techfee:.0%}가 기준 {lo:.0%}~{hi:.0%} 밖(R04)")

    return {
        "tasks": rows,
        "total_mm": round(total_mm, 4),
        "labor": labor,
        "overhead_rate": inp.overhead,
        "overhead": overhead,
        "techfee_rate": inp.techfee,
        "techfee": techfee,
        "direct": direct,
        "total": total,
        "by_stage": by_stage,
        "by_kind": by_kind,
    }
