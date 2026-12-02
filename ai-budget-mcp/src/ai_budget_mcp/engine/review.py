"""산정서 규칙 검토(R01~R13).

타 산정서 검토에서 얻은 교훈을 규칙으로 옮긴 것이다. 계산이 불가능한 입력(비공표 직무 등)도
검토할 수 있도록 규칙 점검은 입력 자체를 보고, 계산이 필요한 규칙만 엔진을 돌려 본다.
"""
from __future__ import annotations

import re
from datetime import date

from ..schema import Project
from ..standards import Collector
from .ai_work import canonical_job, suggest_job
from .budget import build_budget, cs_maint_rate, maint_rate
from .infra import resolve_mode, resolve_prices

FP_TYPE_WORDS = {"입력", "출력", "조회", "정보관리", "외부연계", "데이터", "트랜잭션",
                 "ILF", "EIF", "EI", "EO", "EQ", "내부논리파일", "외부연계파일", "외부입력", "외부출력", "외부조회"}
CRUD_WORDS = ("수정", "삭제", "변경")  # 등록만 있으면 수정·삭제를 묶어 셌을 가능성

FP_TARGET_WORDS = ("대시보드", "UI", "UX", "화면")
AUDIT_WORDS = ("감리",)
# 가이드 p.153 '단위프로세스 식별 권고 사례' — (단어, 적합 유형, 해설). 절대 기준이 아닌 권고
TYPE_HINTS = [
    ("조회", ("EQ", "EO"), "조회 화면은 EQ(파생·계산이 있으면 EO)"),
    ("검색", ("EQ", "EO"), "검색은 EQ"),
    ("다운로드", ("EQ",), "다운로드는 EQ"),
    ("로그인", ("EQ", "EO"), "암호검증 후 로그인은 EQ"),
    ("사용자인증", ("EQ",), "사용자인증은 EQ"),
    ("통계", ("EO",), "통계기능은 EO"),
    ("그래프", ("EO",), "그래프는 EO"),
    ("업로드", ("EI",), "파일 업로드는 EI"),
    ("적재", ("EI",), "데이터 적재는 EI"),
    ("설정", ("EI",), "설정은 ILF를 변경하므로 EI"),
    ("전송", ("EQ", "EO"), "전송은 EQ 또는 EO"),
    ("발송", ("EQ", "EO"), "단순 발송은 EQ"),
]
ILF_EXCLUDE = [("코드", "코드데이터"), ("임시", "임시파일"), ("첨부", "첨부"), ("로그", "로그 데이터"), ("이력", "이력정보")]
DESIGN_STAGES = ("요구분석", "설계")
# R16: AI 과업과 FP 기능·상용SW가 같은 일을 하는지 — (영역, AI 과업 단어, FP·상용SW 단어, 설명)
OVERLAP_GROUPS = [
    ("데이터 정제·품질", ("정제", "표준화", "품질", "클렌징"), ("품질", "DQ", "정제", "표준화", "적재"),
     "업무 DB 정제·표준화는 AI 학습데이터 구축(가이드: 수집·정제·가공·검수)이 아니라 데이터 전환·품질관리 영역. "
     "이미 정제된 DB면 불필요하고, FP 적재·품질규칙 기능이나 DQ 도구와 겹침"),
    ("가명처리·비식별", ("가명", "비식별"), ("가명", "비식별"), "가명처리 솔루션(상용SW)·가명처리 기능(FP)과 겹침"),
    ("식별·매칭", ("매칭",), ("매칭 규칙", "매칭규칙"), "사업자번호·대표자 기준 규칙 매칭은 FP 기능으로 충분 — 모델은 규칙으로 안 되는 경우에만"),
    ("조기경보", ("조기경보", "경보"), ("경보 규칙", "경보규칙"), "임계치 기반 경보는 FP 경보규칙 기능 — 예측모형이 필요한 근거 필요"),
]

RULES = {
    "R01": "사업기간이 현재 시점보다 과거",
    "R02": "계획서 구성요소별 FP 0건(커버리지 누락)",
    "R03": "제경비율이 기준 범위 밖",
    "R04": "기술료율이 기준 범위 밖",
    "R05": "이윤율 상한 초과",
    "R06": "KOSA 비공표 직무·단가",
    "R07": "FP 대상 기능을 AI 작업비에 이중 계상",
    "R08": "직접경비에 감리비 혼입",
    "R09": "보정계수 근거 누락",
    "R10": "운영연차 비용 0(후년도 예산 공백)",
    "R11": "가정 단가 미교체(견적 필요)",
    "R12": "별도 과제와 중복 개발 의심",
    "R13": "FP 유형 분류 의심(가이드 권고 사례)",
    "R14": "AI 커스터마이징의 요구사항 분석·설계 중복 산정",
    "R15": "유지관리 요율 기준 밖",
    "R16": "AI 작업과 FP 기능·상용SW 중복 의심",
    "R17": "AI 기능이 있는데 AI 이용량 0(이용료 누락)",
    "R18": "FP 기능목록 작성 방식 의심(규모 과소)",
    "CALC": "엔진 계산 불가",
}


def _ym(s: str | None) -> tuple[int, int] | None:
    if not s:
        return None
    m = re.match(r"\s*(\d{4})\D+(\d{1,2})", s)
    if m:
        return int(m.group(1)), int(m.group(2))
    m = re.match(r"\s*(\d{4})\s*$", s)
    return (int(m.group(1)), 12) if m else None


def review_budget(p: Project, col: Collector, today: date | None = None) -> dict:
    std = col.std
    today = today or date.today()
    findings: list[dict] = []

    def add(rule, severity, detail, where=""):
        findings.append({"rule": rule, "title": RULES[rule], "severity": severity, "detail": detail, "where": where})

    info, fp, ai = p.project, p.fp, p.ai_work
    r09 = None

    # R01 사업기간
    # 예산을 새로 요구하는 단계이므로 시작 시점이 이미 지났으면 편성·집행이 불가능하다
    start = _ym(info.period.start) if info.period else None
    if start and start < (today.year, today.month):
        add("R01", "error", f"사업 시작 {start[0]}.{start[1]:02d}가 검토일({today:%Y.%m}) 이전 — 예산 편성·집행 불가, 연도 정정 필요",
            "project.period")
    elif info.build_year < today.year:
        add("R01", "error", f"구축연도 {info.build_year}가 검토일({today.year}) 이전", "project.build_year")

    # R02 계획서 구성요소 커버리지
    if p.review.plan_components:
        for c in p.review.plan_components:
            keys = [c.code, c.name, *c.keywords]
            hit = [f for f in fp.functions if any(k and (k in f.src or k in f.sub or k in f.name) for k in keys)]
            if not hit:
                add("R02", "error", f"계획서 구성요소 {c.code} {c.name}에 해당하는 FP 기능이 없음", "fp.functions")
    else:
        add("R02", "info", "review.plan_components 미입력 — 계획서 구성요소 커버리지 점검 생략", "review")

    # R03·R04·R05 요율
    lo, hi = std.value("overhead_range")
    if not lo <= ai.overhead <= hi:
        add("R03", "error", f"제경비율 {ai.overhead:.0%} — 기준 {lo:.0%}~{hi:.0%}", "ai_work.overhead")
    lo, hi = std.value("techfee_range")
    if not lo <= ai.techfee <= hi:
        add("R04", "error", f"기술료율 {ai.techfee:.0%} — 기준 {lo:.0%}~{hi:.0%}", "ai_work.techfee")
    pmax = std.value("profit_max")
    if fp.profit > pmax:
        add("R05", "error", f"이윤율 {fp.profit:.0%} — 상한 {pmax:.0%}", "fp.profit")

    # R06 비공표 직무
    for i, t in enumerate(ai.tasks):
        if canonical_job(t.job, std.jobs, std.job_meta) is None:
            add("R06", "error", f"'{t.job}'은(는) KOSA 공표 17개 직무가 아님 — {suggest_job(t.job, std.job_meta)}로 대체",
                f"ai_work.tasks[{i}] {t.name}")

    # R07 FP 대상 기능의 AI 작업비 이중 계상
    for i, t in enumerate(ai.tasks):
        w = [x for x in FP_TARGET_WORDS if x in t.name or x in t.note]
        if w:
            add("R07", "warning", f"AI 과업 '{t.name}'에 FP 개발 대상({'·'.join(w)})이 포함 — 개발비(EO/EQ)와 중복 여부 확인",
                f"ai_work.tasks[{i}]")

    # R08 직접경비 내 감리
    for sec, items in (("fp", fp.direct_items), ("ai_work", ai.direct_items)):
        for i, d in enumerate(items):
            if any(x in d.name for x in AUDIT_WORDS):
                add("R08", "error", f"직접경비 '{d.name}'에 감리 포함 — 감리는 별도 감리용역 비목으로 분리",
                    f"{sec}.direct_items[{i}]")

    # R09 보정계수 근거
    if fp.factor_override is not None:
        add("R09", "error", f"보정계수 단일값 {fp.factor_override} — 규모·연계·성능·운영환경·보안 계수별 수준 필요", "fp.factor_override")
    elif fp.levels is None:
        add("R09", "error", "보정계수 수준 미입력", "fp.levels")
    else:
        from .factors import labels, unconfirmed_levels
        unc = unconfirmed_levels(fp)
        if unc:
            add("R09", "warning", f"보정계수 미확정: {labels(unc)} — 근거 없이 중립값(1.00) 임시 적용. "
                "계획서 근거를 적거나 사용자에게 수준을 확인(중립값 유지 시 '가정 승인: 사유' 기록)", "fp.level_basis")
            r09 = findings[-1]   # 예산 범위는 아래 계산 뒤에 덧붙인다

    # R12 별도 과제 중복 — 모델 개발(AI 과업)만 본다. FP 기능은 결과를 보관·표시할 뿐이라 제외
    for sp in p.review.separate_projects:
        for i, t in enumerate(ai.tasks):
            k = [x for x in sp.keywords if x in t.name]
            if k:
                add("R12", "warning", f"AI 과업 '{t.name}'이 별도 과제 '{sp.name}'와 중복 의심({'·'.join(k)}) — 결과 연계(EIF)로 대체 검토",
                    f"ai_work.tasks[{i}]")

    # R13 FP 유형 — 가이드 권고 사례(p.153)
    for i, f in enumerate(fp.functions):
        where = f"fp.functions[{i}]"
        if f.type in ("ILF", "EIF"):
            hit = [why for w, why in ILF_EXCLUDE if w in f.name]
            if hit:
                add("R13", "info", f"'{f.name}'({f.type}) — 가이드는 {'·'.join(hit)}를 논리파일에서 제외 권고. "
                    "업무 데이터라면 유지(권고는 절대 기준 아님)", where)
            continue
        if f.type == "EI" and "화면" in f.name:
            add("R13", "warning", f"'{f.name}'이 EI — 화면 표시는 EQ/EO, 등록·수정·삭제만 EI", where)
            continue
        for w, ok, why in TYPE_HINTS:
            if w in f.name and f.type not in ok:
                add("R13", "warning", f"'{f.name}'이 {f.type} — {why}(가이드 권고)", where)
                break

    # R14 시스템통합형: AI 커스터마이징과 구축·개발의 요구분석·설계 중복(가이드 p.159·165)
    if fp.functions:
        dup = [(i, t) for i, t in enumerate(ai.tasks) if t.stage in DESIGN_STAGES]
        if dup:
            mm = sum(t.mm for _, t in dup)
            add("R14", "error",
                f"FP 개발과 AI 커스터마이징을 함께 산정하면서 AI 과업에 요구분석·설계 {mm:g} M/M({len(dup)}건) 계상 — "
                "가이드는 시스템통합형에서 분석·설계 중복 산정 금지(예: AI 커스터마이징 산정 시 요구사항 분석/설계 제외). "
                "build_budget은 이 경우 산정을 거부함(R-4). 데이터·모델 설계는 '데이터구축'·'모델구현·학습' 단계로 넣을 것",
                ", ".join(f"ai_work.tasks[{i}]" for i, _ in dup))

    # R15 유지관리 요율
    m_rate = maint_rate(p.ops)
    lo, hi = std.value("maint_rate_range")
    if not lo <= m_rate <= hi:
        add("R15", "error", f"SW 유지관리 요율 {m_rate:.1%} — 기준 {lo:.0%}~{hi:.0%}(10 + 5×TMP/100)", "ops.maint")
    if p.ops.maint_include_ai_work:
        add("R15", "warning", "유지관리 요율 대상에 AI 작업비 포함 — 요율제 대상은 SW개발비 재산정가", "ops.maint_include_ai_work")
    if p.commercial_sw:
        c_rate = cs_maint_rate(p.ops, Collector(std))
        g = std.value("cs_maint_grades").values()
        if not min(g) <= c_rate <= max(g):
            add("R15", "error", f"상용SW 유지관리 요율 {c_rate:.0%} — 등급별 요율 {min(g):.0%}~{max(g):.0%}(1~5등급)", "ops.cs_maint")

    # R16 AI 작업과 FP·상용SW 중복 — FP 단가는 분석~시험 전 공정을 포함하므로 같은 일을 AI 작업비로 다시 계상하지 않는다
    others = [(f"FP {f.type} '{f.name}'", f.name) for f in fp.functions] +              [(f"상용SW '{c.name}'", c.name) for c in p.commercial_sw]
    for area, ai_words, other_words, why in OVERLAP_GROUPS:
        hit_t = [(i, t) for i, t in enumerate(ai.tasks) if any(w in t.name for w in ai_words)]
        hit_o = [lab for lab, name in others if any(w in name for w in other_words)]
        if hit_t and hit_o:
            for basis, group in ((False, [x for x in hit_t if not x[1].overlap_basis]),
                                 (True, [x for x in hit_t if x[1].overlap_basis])):
                if not group:
                    continue
                mm = sum(t.mm for _, t in group)
                head = (f"[{area}] AI 과업 {mm:g} M/M({', '.join(sorted({t.name for _, t in group}))})이 "
                        f"{', '.join(hit_o[:4])}{' 외' if len(hit_o) > 4 else ''}와 겹침")
                tail = ("근거 기재됨: " + " / ".join(t.overlap_basis for _, t in group)) if basis else why
                add("R16", "info" if basis else "warning", f"{head} — {tail}",
                    ", ".join(f"ai_work.tasks[{i}]" for i, _ in group))

    # R17 AI 이용량 0 — AI 과업이 있는데 추론 이용량이 없으면 이용료가 0원으로 빠진다
    if ai.tasks:
        if p.infra is None:
            add("R17", "warning", "AI 과업이 있는데 인프라·AI 이용량(infra)이 없음 — 클라우드·AI 이용료가 0원", "infra")
        else:
            u = p.infra.ai_usage
            mode, _ = resolve_mode(u)
            if not u.review_cases and not u.query_users:
                if u.confirmed_zero:
                    add("R17", "info", "AI 이용량 0 — 사용자가 확인함(confirmed_zero). 추론비 0원", "infra.ai_usage")
                elif mode == "API":
                    add("R17", "warning", "AI 과업이 있는데 검토 건수·질의 사용자가 모두 0 — API 이용료가 0원으로 계상됨. "
                        "계획서의 연간 처리 건수·이용자 수를 넣으세요", "infra.ai_usage")
                else:
                    add("R17", "info", "자체GPU인데 이용량이 0 — GPU 장수는 최소값(이중화)으로 잡힘. 처리량 근거 확인", "infra.ai_usage")
            if u.network is None and u.mode == "auto":
                add("R17", "info", "운영망(network) 미입력 — LLM을 API로 가정. 폐쇄망이면 자체GPU로 바뀌어 비용이 크게 달라짐", "infra.ai_usage.network")

    # R18 FP 작성 방식 — 서브시스템을 유형 이름으로 쓰거나 등록·수정·삭제를 하나로 묶으면 규모가 작게 잡힌다
    if fp.functions:
        type_subs = sorted({f.sub for f in fp.functions if f.sub.strip().split(".")[-1].strip() in FP_TYPE_WORDS})
        if type_subs:
            add("R18", "warning", f"서브시스템 이름이 FP 유형 이름({', '.join(type_subs)}) — 업무 영역(예: 평가자료관리·AI평가보조)별로 "
                "나눠야 기능 누락을 점검할 수 있음", "fp.functions[].sub")
        ei = [f for f in fp.functions if f.type == "EI"]
        if len(ei) >= 3 and all(f.qty <= 1 for f in ei) and not any(w in f.name for f in ei for w in CRUD_WORDS):
            add("R18", "warning", f"EI {len(ei)}건이 모두 수량 1이고 등록·수정·삭제 구분이 없음 — 가이드는 단위프로세스별로 세므로 "
                "관리 대상마다 보통 EI 3(등록·수정·삭제). 묶어 셌다면 FP가 작게 잡힘", "fp.functions")
        if all(f.qty == 1 for f in fp.functions) and len(fp.functions) >= 10:
            add("R18", "info", "모든 기능의 수량이 1 — 반복 기능(등록·수정·삭제, 평가별 리포트 등)을 수량으로 반영했는지 확인", "fp.functions")

    # R10·R11 — 계산 필요
    computed = None
    try:
        computed = build_budget(p, Collector(std))
    except ValueError as e:
        add("CALC", "info", f"엔진 계산 불가(위 오류 정정 후 재검토): {e}", "")
    rng = computed["summary"].get("request_total_range") if computed else None
    if rng and r09 is not None:
        r09["detail"] += (f" 확정 전 예산 요구액 범위 {rng['min']:,}~{rng['max']:,}천원"
                          f"(현재 {computed['summary']['request_total']:,}천원).")
    if info.ops_years == 0:
        add("R10", "error", "운영 연차 0 — 운영·유지관리비 미계상으로 후년도 예산 공백", "project.ops_years")
    elif computed:
        s = computed["summary"]
        for y, e in zip(s["years"][1:], s["estimate"][1:]):
            if e == 0:
                add("R10", "error", f"{y}년 운영비 0원", "summary")

    if p.infra is not None:
        try:
            _, unreplaced = resolve_prices(p.infra, Collector(std))
        except ValueError:
            unreplaced = []
        if unreplaced:
            labels = [std.assumptions["prices"][k]["label"] for k in unreplaced]
            add("R11", "info", f"가정 단가 그대로 사용({len(labels)}종): {', '.join(labels)}", "infra.prices")
    for sec, items in (("commercial_sw", p.commercial_sw), ("hardware", p.hardware)):
        for i, it in enumerate(items):
            if not it.quoted:
                add("R11", "info", f"'{it.name}' 단가 견적 미반영", f"{sec}[{i}]")

    order = {"error": 0, "warning": 1, "info": 2}
    findings.sort(key=lambda f: (order[f["severity"]], f["rule"]))
    counts = {s: sum(1 for f in findings if f["severity"] == s) for s in order}
    return {
        "as_of": today.isoformat(),
        "counts": counts,
        "rules_triggered": sorted({f["rule"] for f in findings if f["severity"] != "info"}),
        "findings": findings,
        "rules": RULES,
        "summary": computed["summary"] if computed else None,
    }
