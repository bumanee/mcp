"""기능 카탈로그로 프로젝트 초안 만들기(draft_from_features).

LLM은 사업계획서에서 기능 '유형'(템플릿)과 이름·규모만 고른다. FP 기능목록·AI 과업(M/M)·이용량·보정 수준은
이 모듈이 표준 패턴과 규칙으로 펼치므로, 같은 선택이면 어느 LLM이 불러도 같은 초안이 나온다.
"""
from __future__ import annotations

import hashlib
import json
from functools import lru_cache
from importlib import resources

from ..schema import DraftContext, DraftFeature, Project
from .factors import RANGE_TEXT, unconfirmed_basis
from .selection import selection_id

ONCE_ONLY = {"common_security", "ai_governance"}


@lru_cache(maxsize=1)
def catalog() -> dict:
    return json.loads(resources.files("ai_budget_mcp.data").joinpath("feature_templates.json").read_text(encoding="utf-8"))


def _link_level(n: int) -> int:
    """가이드 표3-24 연계복잡성: 타기관 수 → 수준."""
    return 1 if n <= 0 else 2 if n <= 2 else 3 if n <= 5 else 4 if n <= 10 else 5


def _half(x: float) -> float:
    return max(0.5, round(x * 2) / 2)


def expected_task(ref: str) -> dict | None:
    """catalog_ref('템플릿/규모/순번')로 카탈로그 과업을 다시 만든다 — 서버가 초안 밖 과업을 가려내는 데 쓴다(무상태)."""
    try:
        tid, size, idx = ref.split("/")
        cat = catalog()
        t = next(x for x in cat["templates"] if x["id"] == tid)
        a = t["ai_tasks"][int(idx)]
        mult = cat["sizes"][size]
    except (ValueError, StopIteration, IndexError, KeyError):
        return None
    return {"kind": a["kind"], "stage": a["stage"], "job": a["job"], "mm": _half(a["mm"] * mult)}


def make_draft_id(functions: list, tasks: list) -> str:
    """초안 ID = 카탈로그 버전 + 초안 내용(FP 행·AI 과업)의 해시. 같은 선택이면 같은 ID."""
    body = json.dumps({"f": functions, "t": tasks}, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return f"{catalog()['version']}:{hashlib.sha256(body.encode()).hexdigest()[:16]}"


def draft_from_features(features: list[DraftFeature], ctx: DraftContext) -> dict:
    cat = catalog()
    tmpl = {t["id"]: t for t in cat["templates"]}
    unknown = sorted({f.template for f in features} - set(tmpl))
    if unknown:
        raise ValueError(f"알 수 없는 템플릿: {unknown}. 사용 가능: {sorted(tmpl)}")

    functions, tasks, trace, confirm = [], [], [], []
    seen_once, review, query, train = set(), False, False, 0
    for idx, f in enumerate(features):
        t = tmpl[f.template]
        if t["id"] in ONCE_ONLY:
            if t["id"] in seen_once:
                confirm.append(f"'{t['name']}'은(는) 사업에 하나만 둡니다 — {idx + 1}번째 선택은 제외했습니다")
                continue
            seen_once.add(t["id"])
        name = f.name or t["name"]
        sub = f.sub or name
        src = f"{t['id']}#{idx + 1}" + (f" {f.src}" if f.src else "")
        start_fn, start_task = len(functions), len(tasks)
        if t["fp_per_count"]:
            # items(엔티티·연계·화면 이름)가 있으면 그 수만큼, 없으면 count만큼 반복
            names = f.items or ([name] if f.count == 1 else [f"{name} {i}" for i in range(1, f.count + 1)])
            for i, each in enumerate(names, 1):
                for item in t["fp_per_count"]:
                    pattern = item["name"]
                    if "{i}" in pattern:  # 예: 대시보드 '{name} {i}' — 이름을 주면 그 이름만, 아니면 번호를 붙인다
                        nm = each if f.items else pattern.format(name=name, i=i)
                    else:
                        nm = pattern.format(name=each)
                    functions.append({"sub": sub, "name": nm, "type": item["type"], "qty": item["qty"], "src": src})
        for item in t["fp_once"]:
            functions.append({"sub": sub, "name": item["name"].format(name=name, i=1), "type": item["type"],
                              "qty": item["qty"], "src": src})
        mult = cat["sizes"][f.size]
        for k, a in enumerate(t["ai_tasks"]):
            task = {"name": a["name"].format(name=name), "kind": a["kind"], "stage": a["stage"], "job": a["job"],
                    "mm": _half(a["mm"] * mult), "note": f"카탈로그 {t['id']}({f.size})",
                    "catalog_ref": f"{t['id']}/{f.size}/{k}"}
            if a.get("overlap_basis"):
                task["overlap_basis"] = a["overlap_basis"]
            tasks.append(task)
        usage = t.get("usage", {})
        review |= bool(usage.get("review"))
        query |= bool(usage.get("query"))
        train += t.get("train_hours", 0) * (mult if t.get("train_hours") else 0)
        trace.append({"feature": idx + 1, "template": t["id"], "name": name, "size": f.size,
                      "count": len(f.items) if f.items else f.count,
                      "fp_rows": len(functions) - start_fn, "ai_tasks": len(tasks) - start_task})

    if "common_security" not in seen_once:
        confirm.append("공통(사용자·권한·접속기록) 템플릿이 없습니다 — 신규 시스템이면 common_security를 추가하세요")
    if tasks and "ai_governance" not in seen_once:
        confirm.append("AI 기능이 있는데 AI 안전·신뢰 관리(ai_governance)가 없습니다 — 가드레일·결과 피드백 필요 여부 확인")

    # 보정 수준 — 근거가 주어지면 규칙으로, 없으면 '미확정'으로 중립값(1.00)을 임시 적용하고 확인을 요청한다
    levels, basis = {"link": 3, "perf": ctx.perf_level or 3, "env": ctx.env_level or 2, "sec": 2}, {}
    if ctx.external_agencies is not None:
        levels["link"] = _link_level(ctx.external_agencies)
        basis["link"] = f"타기관 연계 {ctx.external_agencies}개 → 수준{levels['link']}(가이드 표3-24)"
    else:
        basis["link"] = unconfirmed_basis("link")
        confirm.append(f"[보정계수 미확정] 연계 타기관 수(context.external_agencies) — 연계복잡성 계수 {RANGE_TEXT['link']}로 개발비가 달라집니다")
    if ctx.security_requirements is not None:
        n = len(ctx.security_requirements)
        levels["sec"] = min(5, max(1, n))
        basis["sec"] = f"보안 요구사항 {n}가지({', '.join(ctx.security_requirements)}) → 수준{levels['sec']}"
    else:
        basis["sec"] = unconfirmed_basis("sec")
        confirm.append(f"[보정계수 미확정] 보안 요구사항 목록(context.security_requirements: 암호화·웹취약점 점검·시큐어코딩·"
                       f"개인정보보호 등) — 보안성 계수 {RANGE_TEXT['sec']}")
    if ctx.perf_level:
        basis["perf"] = f"성능 수준{levels['perf']}(context.perf_level)"
    else:
        basis["perf"] = unconfirmed_basis("perf")
        confirm.append(f"[보정계수 미확정] 성능 요구수준(context.perf_level 1~5, 가이드 표3-24) — 성능 계수 {RANGE_TEXT['perf']}")
    if ctx.env_level:
        basis["env"] = f"운영환경 수준{levels['env']}(context.env_level)"
    else:
        basis["env"] = unconfirmed_basis("env")
        confirm.append(f"[보정계수 미확정] 운영환경 호환성(context.env_level 1~5, 가이드 표3-24) — 운영환경 계수 {RANGE_TEXT['env']}")

    # 이용자 수는 금액 영향이 작아 묻지 않고 기본값으로 표시한다(핵심 3개는 아래 core_questions)
    if not ctx.users:
        confirm.append("이용자 그룹별 인원(context.users)이 없습니다 — 서버 규모가 최소(이중화)로 잡힙니다(기본값 표시)")

    n = 1 + ctx.ops_years
    train_hours = [round(train)] + [round(train / 2)] * ctx.ops_years if train else [0] * n
    from .gate import core_questions  # 순환 import 방지
    # 입력 출처(R-6): context.sources를 옮기고, 비어 있는 부가 항목은 '기본값'으로 표시한다. 핵심 3개는 자동 표시하지 않는다
    sources = {k: v.model_dump() for k, v in ctx.sources.items()}
    defaults = {"external_agencies": ctx.external_agencies is None, "security_requirements": ctx.security_requirements is None,
                "users": not ctx.users, "data": not ctx.data_gb, "audit": True}
    for k, is_default in defaults.items():
        if is_default and k not in sources:
            sources[k] = {"source": "default", "evidence": "감리비 구축비 4% 가정" if k == "audit" else "계획서·사용자 입력 없음 — 기본값"}
    usage = {"mode": "auto", "network": ctx.network,
             "review_cases": ctx.review_cases if review else 0,
             "query_users": ctx.query_users if query else 0,
             "train_hours": train_hours, "confirmed_zero": ctx.confirmed_zero}
    for k in ("query_daily", "active_days", "gpu_operation", "gpu_months"):
        if getattr(ctx, k) is not None:
            usage[k] = getattr(ctx, k)
    project = {
        "project": {"name": ctx.project_name, "build_year": ctx.build_year, "ops_years": ctx.ops_years,
                    "vat": 0.10, "plan_source": ctx.plan_source},
        "fp": {"levels": levels, "level_basis": basis, "profit": 0.25, "functions": functions},
        "ai_work": {"overhead": 1.44, "techfee": 0.20, "tasks": tasks},
        "infra": {"users": ctx.users, "data": {"source_gb": ctx.data_gb}, "ai_usage": usage},
        "commercial_sw": [], "ops": {}, "review": {},
        "draft_id": make_draft_id(functions, tasks),
        "selection_id": selection_id(features, cat["version"]),
        "sources": sources,
    }
    core = core_questions(Project.model_validate(project))  # 초안이 스키마를 통과하는지도 함께 확인
    total_fp_rows = len(functions)
    return {
        "project": project,
        "trace": trace,
        "core_questions": core,
        "unconfirmed_factors": [k for k, b in basis.items() if b.startswith("미확정")],
        "to_confirm": confirm,
        "summary": {"features": len(features), "fp_rows": total_fp_rows,
                    "ai_mm": round(sum(t["mm"] for t in tasks), 2), "catalog_version": cat["version"],
                    "selection_id": project["selection_id"]},
        "basis_note": "FP 가중치·단가·임금은 공표 기준이지만, 카탈로그의 기능 패턴·AI M/M·규모 배수·학습시간은 시범 사례에서 출발한 "
                      "개발자 가정값입니다(공표 기준 아님). 담당자가 확인·조정한 뒤 확정하세요.",
        "next": ("core_questions(운영망·AI 이용량·구축연도)는 계획서에 있으면 project.sources에 {source:'plan', evidence:'쪽 번호와 문구'}로 "
                 "적으세요. 없으면 build_budget을 부르면 확인 번호(confirm_id)가 붙은 질문이 돌아오니, 그 질문을 사용자에게 묻고 "
                 "{source:'user', confirm_id, answer:'사용자 답변 요지'}로 표시해 다시 부르세요 — 이 셋이 확인되지 않으면 금액이 나오지 않습니다. "
                 "to_confirm 중 [보정계수 미확정] 항목은 개발비를 함께 최대 −27%~+57% 바꾸므로 계획서 근거를 찾아 context에 넣거나 "
                 "사용자에게 수준을 확인하세요. 근거 없이 중립값을 그대로 쓰려면 사용자 승인을 받아 fp.level_basis에 '가정 승인: 사유'로 "
                 "적습니다(승인 전에는 결과에 예산 범위가 함께 표시됩니다). 이용자 수 등 나머지는 기본값으로 둬도 됩니다. "
                 "AI 과업은 고치지 말고(catalog_ref·draft_id 유지) 줄이거나 빼는 것만 허용됩니다. "
                 "기능목록의 이름·수량은 계획서에 맞게 조정할 수 있지만 등록·수정·삭제는 EI 3으로 유지합니다."),
    }
