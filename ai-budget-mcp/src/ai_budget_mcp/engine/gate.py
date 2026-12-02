"""재현성 게이트 — 같은 계획서면 어느 LLM이 불러도 같은 금액이 나오도록, 서버가 산정 전에 입력을 강제로 점검한다.

- R-1 핵심 3개(운영망·AI 이용량·구축연도)가 계획서 근거(plan)나 사용자 확인(user) 없이 들어오면 금액 대신 질문을 돌려준다.
  plan은 근거에 쪽 번호가 있어야 하고, user는 서버가 질문과 함께 준 확인 번호(confirm_id)와 사용자 답변 요지(answer)가
  있어야 인정한다 — LLM이 질문 단계를 건너뛰고 스스로 '사용자 확인'이라고 적는 것을 막는다.
  (서버는 사람이 실제로 답했는지까지는 증명할 수 없다. 질문이 LLM에 전달됐다는 것과 답변 요지가 기록됐다는 것만 보장한다.)
  AI 기능이 있는데 이용량이 0이면 confirmed_zero가 있을 때만 허용한다.
- R-3 AI 과업은 draft_from_features 초안(draft_id·catalog_ref)에서만. 카탈로그 밖 과업은 overlap_basis 근거가 있어야 한다.
- R-4 FP 개발과 함께 산정하면 AI 과업의 요구분석·설계 단계는 거부한다(가이드 p.165).
LLM의 판단(안내문 준수 여부)에 기대지 않고 서버가 막는 것이 목적이다.
"""
from __future__ import annotations

import hashlib
import hmac
import os
import re
import secrets

from ..schema import Project
from .draft import catalog, expected_task
from .infra import resolve_mode

OK_SOURCES = ("user", "plan")
DESIGN_STAGES = ("요구분석", "설계")
MIN_BASIS = 10   # 카탈로그 밖 과업 근거의 최소 글자 수(빈 말 방지)
PAGE_RE = re.compile(r"\d+\s*(쪽|페이지|면)|\bpp?\.?\s*\d+", re.IGNORECASE)   # 계획서 근거의 쪽 번호
MIN_ANSWER = 2
_PROCESS_SECRET = secrets.token_bytes(32)   # 비밀값 설정이 없을 때(로컬 stdio) 프로세스 동안만 유효


def _confirm_secret() -> bytes:
    for k in ("AI_BUDGET_CONFIRM_SECRET", "AI_BUDGET_LINK_SECRET", "MCP_ACCESS_TOKEN"):
        v = os.environ.get(k, "").strip()
        if v:
            return hashlib.sha256(b"ai-budget-confirm:" + v.encode()).digest()
    return _PROCESS_SECRET


def confirm_id(key: str, p: Project) -> str:
    """질문 확인 번호 — 항목 키와 초안 ID에 묶인 서버 서명(무상태). 질문을 받은 응답에서만 얻을 수 있다."""
    msg = f"{key}|{p.draft_id or '-'}".encode()
    return "c-" + hmac.new(_confirm_secret(), msg, hashlib.sha256).hexdigest()[:12]


def ai_present(p: Project) -> bool:
    if p.ai_work.tasks:
        return True
    u = p.infra.ai_usage if p.infra else None
    return bool(u and (u.review_cases or u.query_users))


def source_issue(p: Project, key: str) -> str | None:
    """핵심 값 출처가 인정되지 않는 이유(인정되면 None)."""
    s = p.sources.get(key)
    if s is None:
        return "출처 표시 없음"
    if s.source == "plan":
        return None if PAGE_RE.search(s.evidence) else "계획서 근거(evidence)에 쪽 번호가 없음(예: '12쪽 추진일정')"
    if s.source == "user":
        if not s.confirm_id:
            return "사용자 확인인데 확인 번호(confirm_id)가 없음 — 이 응답의 질문을 사용자에게 묻고 받은 번호를 적을 것"
        if not hmac.compare_digest(s.confirm_id, confirm_id(key, p)):
            return "확인 번호가 맞지 않음(다른 초안·만료된 번호) — 이 응답의 번호를 쓸 것"
        if len(s.answer.strip()) < MIN_ANSWER:
            return "사용자 답변 요지(answer)가 없음"
        return None
    return "기본값(default)은 핵심 값에 쓸 수 없음"


def _src_ok(p: Project, key: str) -> bool:
    return source_issue(p, key) is None


def core_questions(p: Project, with_ids: bool = False) -> list[dict]:
    """금액을 크게 흔드는 핵심 3개 중 확인되지 않은 것만 질문으로 만든다(그 외 항목은 묻지 않는다).
    with_ids면 질문마다 확인 번호와 출처가 인정되지 않은 이유를 붙인다(build_budget·export_xlsx 응답용)."""
    qs = _questions(p)
    if with_ids:
        for q in qs:
            q["confirm_id"] = confirm_id(q["key"], p)
            q["source_issue"] = source_issue(p, q["key"])
    return qs


def _questions(p: Project) -> list[dict]:
    qs = []
    if not _src_ok(p, "build_year"):
        qs.append({"key": "build_year", "fields": ["project.build_year", "project.ops_years"],
                   "question": f"구축연도와 운영 연수가 맞습니까? (현재 {p.project.build_year}년 구축, {p.project.ops_years}년 운영) "
                               "계획서 일정표에 있으면 그 쪽·문구를 근거로 적어 주세요.",
                   "why": "적용 단가 연도와 연차별 배분을 정합니다"})
    if not ai_present(p):
        return qs
    u = p.infra.ai_usage if p.infra else None
    if u is None or u.network is None or not _src_ok(p, "network"):
        cur = f" (현재 입력: {u.network})" if u and u.network else ""
        qs.append({"key": "network", "fields": ["infra.ai_usage.network"],
                   "question": f"시스템 운영망은 인터넷망입니까, 폐쇄망(내부망)입니까?{cur}",
                   "why": "외부 LLM API(토큰 과금)와 자체 GPU 운영 사이에 연 수억 원 차이가 납니다"})
    usage_q = []
    if u is None:
        usage_q.append("연간 AI 검토 건수 또는 질의 사용자 수·1인당 하루 질의 수·연간 이용 일수")
    else:
        mode = resolve_mode(u)[0]
        zero = not u.review_cases and not u.query_users
        if not _src_ok(p, "ai_usage"):
            usage_q.append("AI 이용량(연간 검토 건수, 또는 질의 사용자 수·1인당 하루 질의 수·연간 이용 일수)이 계획서에 있는지, "
                           "없으면 얼마로 할지")
        if zero and not u.confirmed_zero:
            usage_q.append("AI 기능이 있는데 이용량이 0입니다 — 실제 이용량, 또는 0이 맞다면 confirmed_zero 확인")
        if u.query_users and (u.query_daily is None or u.active_days is None):
            usage_q.append("질의 사용자 1인당 하루 질의 수(query_daily)와 연간 이용 일수(active_days, 시즌제면 실제 운영 일수)")
        if mode != "API" and not zero:
            if u.active_days is None and "active_days" not in " ".join(usage_q):
                usage_q.append("연간 AI 이용 일수(active_days) — 상시 운영인지, 매칭·평가 시즌에만 쓰는지")
            if u.gpu_operation is None:
                usage_q.append("자체 GPU를 상시 임차할지, 시즌 기간에만 임차할지(gpu_operation 상시/기간, 기간이면 gpu_months)")
    if usage_q:
        qs.append({"key": "ai_usage",
                   "fields": ["infra.ai_usage.review_cases", "infra.ai_usage.query_users", "infra.ai_usage.query_daily",
                              "infra.ai_usage.active_days", "infra.ai_usage.gpu_operation", "infra.ai_usage.confirmed_zero"],
                   "question": "AI 이용량을 확인해 주세요: " + " / ".join(usage_q),
                   "why": "추론비가 3년 합계 0원~수십억 원으로 흔들립니다"})
    return qs


def violations(p: Project) -> list[dict]:
    """LLM이 고쳐야 하는 규칙 위반(R-3·R-4). 사용자에게 물을 일이 아니다."""
    out = []
    tasks = p.ai_work.tasks
    # R-4 요구분석·설계 중복
    if p.fp.functions:
        dup = [i for i, t in enumerate(tasks) if t.stage in DESIGN_STAGES]
        if dup:
            out.append({"rule": "R-4", "where": [f"ai_work.tasks[{i}]" for i in dup],
                        "message": "FP 개발과 AI 커스터마이징을 함께 산정할 때는 AI 과업에 요구분석·설계 단계를 넣을 수 없습니다"
                                   "(FP 단가가 분석~시험 전 공정을 포함, 가이드 p.165). 해당 과업을 빼세요."})
    # R-3 카탈로그 초안
    if tasks:
        ver = catalog()["version"]
        if not p.draft_id:
            out.append({"rule": "R-3", "where": ["draft_id"],
                        "message": "AI 과업이 있는데 draft_id가 없습니다. AI 과업을 직접 쓰지 말고 list_feature_templates → "
                                   "draft_from_features로 초안을 만든 뒤 그 project를 그대로 build_budget에 넣으세요."})
        elif p.draft_id.split(":", 1)[0] != ver:
            out.append({"rule": "R-3", "where": ["draft_id"],
                        "message": f"초안의 카탈로그 버전({p.draft_id.split(':', 1)[0]})이 현재({ver})와 다릅니다 — draft_from_features를 다시 부르세요."})
        for i, t in enumerate(tasks):
            exp = expected_task(t.catalog_ref) if t.catalog_ref else None
            why = None
            if t.catalog_ref and exp is None:
                why = f"알 수 없는 catalog_ref '{t.catalog_ref}'"
            elif exp is not None:
                diff = [k for k in ("kind", "stage", "job") if getattr(t, k) != exp[k]]
                if diff:
                    why = f"카탈로그 과업과 {', '.join(diff)}이(가) 다름"
                elif t.mm > exp["mm"] + 1e-9:
                    why = f"카탈로그 M/M {exp['mm']:g}보다 큼({t.mm:g})"
            else:
                why = "카탈로그에 없는 과업"
            if why and len(t.overlap_basis.strip()) < MIN_BASIS:
                out.append({"rule": "R-3", "where": [f"ai_work.tasks[{i}]"],
                            "message": f"'{t.name}': {why} — 카탈로그 밖 과업·증액은 overlap_basis에 계획서 근거(쪽·문구, "
                                       f"FP·상용SW와 겹치지 않는 이유)를 {MIN_BASIS}자 이상 적어야 합니다. 근거가 없으면 빼거나 초안 값으로 되돌리세요."})
    return out


def check(p: Project) -> dict | None:
    """산정해도 되면 None, 아니면 금액 없이 돌려줄 응답."""
    qs, vs = core_questions(p, with_ids=True), violations(p)
    if not qs and not vs:
        return None
    status = "rejected" if vs else "needs_confirmation"
    msg = []
    if qs:
        msg.append("금액을 크게 흔드는 핵심 값이 확인되지 않아 산정하지 않았습니다. 계획서에 있으면 sources에 "
                   "{source:'plan', evidence:'12쪽 해당 문구'}처럼 쪽 번호와 함께 적고, 없으면 아래 질문을 사용자에게 그대로 물어 "
                   "답을 넣은 뒤 sources에 {source:'user', confirm_id:<질문의 confirm_id>, answer:'사용자 답변 요지'}로 표시해 다시 부르세요. "
                   "값을 추정하거나 사용자에게 묻지 않고 '사용자 확인'으로 적지 마세요(답변 요지는 엑셀에 기록됩니다).")
    if vs:
        msg.append("규칙 위반이 있어 산정하지 않았습니다. 사용자에게 묻지 말고 아래대로 입력을 고쳐 다시 부르세요.")
    return {"status": status, "message": " ".join(msg), "questions": qs, "violations": vs,
            "how_to_mark": {"sources.<key>": {"source": "plan", "evidence": "12쪽 '…' (쪽 번호 필수)"},
                            "sources.<key> (사용자 확인)": {"source": "user", "confirm_id": "질문의 confirm_id",
                                                        "answer": "사용자가 답한 내용 요지"}}}
