"""상세 요구사항 초안 생성 — 결정론적(같은 입력 → 같은 출력, LLM 미호출).

입력 경로 2가지
  A) features: ai-budget-mcp와 같은 기능 카탈로그 선택(template·name·count·items·sub·src)
  B) budget_project: ai-budget-mcp가 만든 예산 프로젝트(fp.functions) — 서브시스템 단위로 SFR을 만든다
"""
from __future__ import annotations

import hashlib
import json
import re
from collections import OrderedDict

from .data import CATEGORY_ORDER, catalog, category_names, standards, templates
from .selection import selection_id

PROJECT_TYPES = ("신규개발", "고도화", "유지관리", "ISP")
COLUMN = {"신규개발": 0, "고도화": 0, "유지관리": 1, "ISP": 2}
GENERATIVE_TEMPLATES = {"doc_review", "rag_chatbot"}          # LLM 생성 기능
RAG_TEMPLATES = {"rag_chatbot"}
# AI 템플릿 요구사항 명칭 접미어(계획서 기능명에 이미 같은 뜻이 있으면 붙이지 않음)
AI_SUFFIX = {
    "rag_chatbot": (" AI 질의응답", r"질의|응답|챗|상담봇|Q&A"),
    "doc_review": (" AI 검토·요약", r"검토|요약"),
    "similarity": (" 유사·중복 탐지", r"유사|중복"),
    "entity_matching": (" 매칭·통합", r"매칭|통합"),
    "prediction": (" 예측", r"예측|경보"),
    "causal_analysis": (" 요인 분석", r"분석"),
    "ocr_extract": (" 문서 인식·항목 추출", r"인식|추출|OCR|변환|파싱"),
}
# 요구사항 '정의' 문장 — 카탈로그 설명(기능점수 산정 안내 포함)을 RFP에 그대로 쓰지 않는다
RFP_DEFINITION = {
    "work_records": "{name}의 등록·수정·삭제·조회 등 업무 데이터를 관리하는 기능",
    "external_link": "{name}{을를} 다른 시스템에서 받아 저장·활용하는 연계 기능",
    "doc_review": "AI로 문서를 요약하거나 기준에 따라 검토하고 담당자가 결과를 확정하는 기능",
    "rag_chatbot": "지식 문서를 검색해 근거와 함께 답하는 대화형 서비스",
    "similarity": "유사·중복 사례를 찾아 비교 결과를 제시하는 기능",
    "entity_matching": "여러 출처의 기업·인물 정보를 하나로 연결해 통합 정보를 제공하는 기능",
    "prediction": "과거 데이터로 학습한 모형으로 예측과 조기경보를 제공하는 기능",
    "causal_analysis": "분석 모형으로 성과 요인을 추정해 보고서로 제공하는 기능",
    "ocr_extract": "문서(스캔·PDF 등)에서 내용과 항목을 추출·변환해 저장하고 담당자가 확인하는 기능",
    "dashboard": "{name} 현황을 집계해 보여주는 통계 화면",
    "ai_governance": "AI 서비스의 가드레일, 결과 피드백, 위험 등급·정책을 관리하는 기능",
    "common_security": "사용자·권한·접속기록 등 시스템 공통 관리 기능",
}


def _definition(tid: str, name: str) -> str:
    d = RFP_DEFINITION.get(tid, "{name} 기능")
    return d.replace("{을를}", _josa(name, ("을", "를"))).replace("{name}", name)


AI_TEMPLATES = {"doc_review", "rag_chatbot", "similarity", "entity_matching", "prediction", "causal_analysis", "ocr_extract", "ai_governance"}

# 계획서에서 확인해야 하는 조건 — 값이 없으면 questions로 돌려준다
QUESTIONS = {
    "project_type": "사업 유형은 무엇입니까? (신규개발 / 고도화 / 유지관리 / ISP)",
    "public_facing": "이 AI 서비스를 국민(외부 이용자)에게 직접 제공합니까? (예: 대국민 상담) — 인공지능 기본법 제31조 사전고지·표시 의무 판단",
    "high_impact": "AI 결과가 공공서비스 자격 확인·결정·비용 징수, 채용·대출 심사 등 국민 권리·의무에 영향을 주는 판단에 쓰입니까? — 고영향 AI(기본법 제2조4호) 판단",
    "personal_data": "개인정보를 수집·처리합니까?",
    "automated_decision": "AI 등 시스템이 사람의 개입 없이 개인에 대한 결정(선정·탈락·지원 여부 등)을 내리고, 그 결정이 당사자의 권리·의무에 영향을 줍니까? — 개인정보 보호법 제37조의2 거부·설명 요구 대응(행정기본법 제20조 자동적 처분은 제외)",
    "data_open": "구축하는 데이터를 국민에게 개방(파일·API 제공)합니까? — 공공데이터법 제17·23조 범위 분리·표준·품질 요건",
    "non_public_data": "AI가 비공개(민감·기밀) 업무정보를 처리합니까? — 데이터 보안등급(C/S/O)·유출 방지 요건 판단",
    "external_llm": "외부(민간 클라우드·상용 API) 생성형 AI 모델을 사용합니까?",
    "cloud": "인프라 방식은 무엇입니까? (공통기반 / 민간클라우드 / 자체구축)",
    "system_grade": "이 시스템의 예상 정보시스템 등급은? (안정성 고시 제5조: A1 국가 핵심 / A2 대국민 필수 / A3 행정 중요 내부 / A4 업무 보조 일반) — 가용성·복구 목표가 등급에 따라 정해짐",
    "domain": "AI 활용 분야가 다음 중 어디입니까? (일반 / 보건의료 / 교육 / 금융 / 국방 / 재난안전 / 기타) — 보건의료(의료기기)·학생 평가 등은 고영향 영역이며 분야 법령이 추가됨",
    "procurement": "개발 사업입니까, 상용 SaaS(구독형)를 구매해 도입합니까? (개발 / SaaS구매) — SaaS 구매는 디지털서비스 카탈로그 계약 등 별도 경로(행안부 클라우드 이용 고시 제5조②)이며 개발 전용 요구사항이 빠짐",
    "pricing": "SW 개발비 대가 산정 방식은 무엇입니까? (FP / 투입공수(MM) / SLA) — FP·SLA면 투입인력 요구 불가(과기정통부 지침 제11조③)",
}
CLOUD_VALUES = ("공통기반", "민간클라우드", "자체구축")
PROCUREMENT_VALUES = ("개발", "SaaS구매")
DOMAIN_VALUES = ("일반", "보건의료", "교육", "금융", "국방", "재난안전", "기타")
DOMAIN_COVERED = {"보건의료": "domain_health", "교육": "domain_edu"}
ML_TEMPLATES = {"prediction", "similarity", "entity_matching", "ocr_extract"}
GROUPED_TEMPLATES = {"external_link", "dashboard"}
PRICING_VALUES = ("FP", "MM", "SLA")


class DraftError(ValueError):
    pass


def _tpl_map() -> dict[str, dict]:
    return {t["id"]: t for t in catalog()["templates"]}


# ---------------------------------------------------------------- 조건(트리거)
def resolve_context(ctx: dict, features: list[dict], budget_project: dict | None) -> tuple[dict, list[dict], list[dict]]:
    """context → 트리거(bool) 사전, 질문 목록, 추론 기록."""
    tset = {f.get("template") for f in features}
    inferred = []
    trig: dict[str, bool] = {}

    def val(key):
        v = ctx.get(key)
        return v if v is not None else None

    gen = val("generative")
    if gen is None:
        gen = bool(tset & GENERATIVE_TEMPLATES)
        if budget_project:
            gen = gen or bool(budget_project.get("ai_work", {}).get("tasks"))
        inferred.append({"key": "generative", "value": gen, "from": "선택한 기능 템플릿(AI 생성 기능 유무)"})
    rag = val("rag")
    if rag is None:
        rag = bool(tset & RAG_TEMPLATES)
        inferred.append({"key": "rag", "value": rag, "from": "rag_chatbot 템플릿 유무"})
    finetune = bool(val("finetune"))
    trig.update(generative=bool(gen), rag=bool(rag), finetune=finetune)
    # 비생성형 AI 모델(분류·예측·추출·유사도) — 생성형 여부와 별개로 모델 성능·데이터 요건이 필요
    trig["ml"] = bool(tset & ML_TEMPLATES)
    trig["chat"] = "rag_chatbot" in tset            # 대화형(질의응답) 화면
    trig["doc_ai"] = "doc_review" in tset           # 문서 검토형 — 질문이 아니라 문서를 넣고 결과를 확정
    trig["causal"] = "causal_analysis" in tset      # 성과요인·인과 분석(분류 성능 지표가 아닌 추정 신뢰성)
    trig["training_data"] = bool(val("training_data"))
    # AI 기능이 하나라도 있으면(생성형이 아니어도) — AI 활용 서비스 목록 대상(행안부고시 2026-68 제4조)
    trig["ai"] = bool(gen or rag or finetune or trig["training_data"] or (tset & AI_TEMPLATES)
                      or (budget_project and (budget_project.get("ai_work") or {}).get("tasks")))

    questions = []
    for key in ("public_facing", "high_impact", "personal_data", "non_public_data"):
        v = val(key)
        if v is None:
            questions.append({"key": key, "question": QUESTIONS[key]})
        trig[key] = bool(v)
    # 자동화된 결정 — AI 기능이 있고 개인정보를 처리(또는 미답)할 때만 묻는다
    ad = val("automated_decision")
    if ad is None and trig["ai"] and val("personal_data") is not False:
        questions.append({"key": "automated_decision", "question": QUESTIONS["automated_decision"]})
    trig["automated_decision"] = bool(ad) and val("personal_data") is not False
    od = val("data_open")
    if od is None:
        questions.append({"key": "data_open", "question": QUESTIONS["data_open"]})
    trig["data_open"] = bool(od)
    # 분야 — AI가 있고 고영향이 아니라고 답하지 않았으면 묻는다
    dom = ctx.get("domain")
    if dom is not None and dom not in DOMAIN_VALUES:
        raise DraftError(f"domain은 {DOMAIN_VALUES} 중 하나여야 합니다: {dom}")
    if dom is None and trig["ai"] and val("high_impact") is not False:
        questions.append({"key": "domain", "question": QUESTIONS["domain"]})
    for d, key in DOMAIN_COVERED.items():
        trig[key] = dom == d
    trig["domain_uncovered"] = dom in ("금융", "국방", "재난안전", "기타")
    ext = val("external_llm")
    if ext is None and trig["generative"]:
        questions.append({"key": "external_llm", "question": QUESTIONS["external_llm"]})
    trig["external_llm"] = bool(ext)

    cloud = ctx.get("cloud")
    if cloud is None:
        questions.append({"key": "cloud", "question": QUESTIONS["cloud"]})
    elif cloud not in CLOUD_VALUES:
        raise DraftError(f"cloud는 {CLOUD_VALUES} 중 하나여야 합니다: {cloud}")
    # 도입 방식 — 민간클라우드일 때만 SaaS 구매형인지 묻는다
    proc = ctx.get("procurement")
    if proc is not None and proc not in PROCUREMENT_VALUES:
        raise DraftError(f"procurement는 {PROCUREMENT_VALUES} 중 하나여야 합니다: {proc}")
    if proc is None and cloud == "민간클라우드":
        questions.append({"key": "procurement", "question": QUESTIONS["procurement"]})
    trig["saas"] = proc == "SaaS구매"
    if trig["saas"] and cloud is None:
        cloud = "민간클라우드"
    trig["gov_ai_base"] = cloud == "공통기반"
    trig["cloud"] = cloud in ("공통기반", "민간클라우드")
    # 외부 API를 쓰지 않는 생성형 모델은 자체 운영(기관 전산실이든 민간 클라우드든 GPU 필요)
    trig["self_hosted_model"] = trig["generative"] and (cloud == "자체구축" or (cloud == "민간클라우드" and ext is False))

    pricing = ctx.get("pricing")
    if pricing is None:
        if not trig["saas"]:
            questions.append({"key": "pricing", "question": QUESTIONS["pricing"]})
    elif pricing not in PRICING_VALUES:
        raise DraftError(f"pricing은 {PRICING_VALUES} 중 하나여야 합니다: {pricing}")
    trig["pricing_fp"] = pricing == "FP"
    trig["pricing_mm"] = pricing == "MM"
    return trig, questions, inferred


def _when_ok(when: dict, ptype: str, trig: dict) -> bool:
    if ptype not in when.get("types", PROJECT_TYPES):
        return False
    if not all(trig.get(k) for k in when.get("all", [])):
        return False
    if when.get("any") and not any(trig.get(k) for k in when["any"]):
        return False
    if any(trig.get(k) for k in when.get("none", [])):
        return False
    return True


# ---------------------------------------------------------------- SFR 생성
def _fp_elements(tpl: dict, name: str, i: int | None = None) -> list[dict]:
    out = []
    for x in tpl["fp_per_count"] + tpl["fp_once"]:
        nm = x["name"].replace("{name}", name).replace("{i}", str(i or 1))
        out.append({"type": x["type"], "qty": x["qty"], "name": nm})
    return out


def _josa(word: str, pair: tuple[str, str]) -> str:
    """받침 유무로 조사 선택(을/를 등). 한글이 아니면 뒤 글자(괄호 제외) 기준."""
    w = re.sub(r"\([^)]*\)\s*$", "", word).strip() or word
    ch = w[-1]
    if "가" <= ch <= "힣":
        return pair[0] if (ord(ch) - 0xAC00) % 28 else pair[1]
    if ch.isdigit():  # 영·일·삼… 받침 있는 숫자
        return pair[0] if ch in "013678" else pair[1]
    # 영문은 한국어 읽기 기준: L(엘)·M(엠)·N(엔)·R(알)만 받침
    return pair[0] if ch.upper() in "LMNR" else pair[1]


_ACT = re.compile(r"\s*(등록·수정·삭제|등록·수정|등록·철회|등록|입력|요청·승인|요청|확정·수정|확인·수정|확정|업로드|수신·적재|조회|"
                  r"부여·회수|실행|갱신|배포|발송|검색)(\([^)]*\))?$")


def _activity_sentence(e: dict) -> str:
    """기능 요소 → RFP 문장. 예) '상담 지식 문서 등록·수정·삭제' → '상담 지식 문서를 등록·수정·삭제할 수 있어야 함'."""
    name = re.sub(r"\s*\(HITL\)", "", e["name"]).strip()
    m = _ACT.search(name)
    if m and m.start() > 0:
        obj, verb = name[:m.start()].strip(), m.group(1) + (m.group(2) or "")
        return f"{obj}{_josa(obj, ('을', '를'))} {verb}할 수 있어야 함"
    if e["type"] == "EQ":
        return f"{name} 기능을 제공하여야 함"
    if e["type"] == "EO":
        return f"{name}{_josa(name, ('을', '를'))} 생성하여 제공하여야 함"
    return f"{name} 기능을 제공하여야 함"


def _sfr_from_elements(name: str, definition: str, elems: list[dict], src: str, template: str, ai: bool) -> dict:
    data = [e for e in elems if e["type"] in ("ILF", "EIF")]
    trans = [e for e in elems if e["type"] in ("EI", "EO", "EQ")]
    # RFP 본문에는 기능점수 유형(EI·EO·EQ·ILF·EIF)을 쓰지 않는다 — 유형은 fp 필드와 FP 추적표에만 남긴다
    details = [_activity_sentence(e) for e in trans]
    own = [e["name"] for e in data if e["type"] == "ILF"]
    ext = [re.sub(r"\s*연계( 데이터)?$", "", e["name"]) for e in data if e["type"] == "EIF"]
    if own:
        details.append("관리 대상 데이터: " + ", ".join(own))
    if ext:
        details.append("연계·참조 데이터: " + ", ".join(ext))
    if template in ("doc_review", "ocr_extract", "entity_matching"):
        details.append("AI 결과는 담당자가 확인·수정·확정한 뒤 반영하여야 함")
    if template == "rag_chatbot":
        details.append("답변에는 참조한 근거 문서와 원문 바로가기를 함께 제시하여야 함")
    if template == "ai_governance":
        details.append("피드백·위험등급·탐지 결과는 운영자가 조회·검색하고 조치 결과를 저장할 수 있어야 함")
    related = []
    if data:
        related.append("DAR-STRUCT")
    if any(e["type"] == "EIF" for e in data):
        related.append("INR-SYS")
    if template == "external_link":
        details.append("연계 방식(배치·실시간)·주기·항목을 시스템별로 정의하고, 수신 오류는 내역을 기록하여 운영자에게 알려야 함")
    if template == "dashboard":
        related += ["DAR-STRUCT", "INR-UI"]
        details.append("집계 기준(산식·기준일·대상 범위)을 화면에 함께 표시하여야 함")
    if template == "causal_analysis":
        related += ["PER-CAUSAL"]
    if template in GENERATIVE_TEMPLATES:
        related += ["PER-AIACC", "TER-AI", "SER-AIGUARD"]
    if template in RAG_TEMPLATES:
        related += ["DAR-RAG", "PER-SEARCH", "SFR-AISCOPE"]
    if template == "doc_review":
        related += ["INR-AIREVIEW", "PER-AIDOC"]
    return {
        "category": "SFR", "name": name, "definition": definition,
        "details": details,
        "input": ", ".join(e["name"] for e in trans if e["type"] == "EI") or "-",
        "output": ", ".join(e["name"] for e in trans if e["type"] in ("EO", "EQ")) or "-",
        "deliverables": "요구사항 정의서, 화면 설계서, 프로그램 명세서, 시험 결과서",
        "related_tpl": related, "source": src, "template_id": f"catalog:{template}",
        "fp": elems, "ai": ai, "status": "초안", "basis": ["별표2 기능 요구사항", "실무가이드 Level 4 상세화(p.20)"],
    }


def sfr_from_features(features: list[dict]) -> list[dict]:
    cat = _tpl_map()
    rows = []
    for f in features:
        tid = f.get("template")
        if tid not in cat:
            raise DraftError(f"알 수 없는 기능 템플릿: {tid} (list_feature_templates 참고)")
        tpl = cat[tid]
        base = f.get("name") or tpl["name"]
        src = f.get("src", "")
        names = f.get("items") or ([base] if not tpl["count_label"] else
                                   [base] if (f.get("count") or 1) == 1 else [f"{base} {k}" for k in range(1, (f.get("count") or 1) + 1)])
        ai = tid in AI_TEMPLATES
        once = [{"type": x["type"], "qty": x["qty"], "name": x["name"].replace("{name}", base).replace("{i}", "1")}
                for x in tpl["fp_once"]]          # 반복 템플릿이라도 기능당 한 번만(ai-budget과 같게)

        def per(nm, k):
            out = []
            for x in tpl["fp_per_count"]:
                if "{i}" in x["name"]:           # 대시보드 '{name} {i}' — 이름을 주면 그 이름, 아니면 번호
                    n = nm if f.get("items") else x["name"].replace("{name}", base).replace("{i}", str(k))
                else:
                    n = x["name"].replace("{name}", nm)
                out.append({"type": x["type"], "qty": x["qty"], "name": n})
            return out

        if tid in GROUPED_TEMPLATES:     # 연계·대시보드 — 기능 하나에 대상들을 세부 활동(Level 4)으로
            elems = [e for k, nm in enumerate(names, 1) for e in per(nm, k)] + once
            suffix = {"external_link": " 연계"}.get(tid, "")
            title = base if base.endswith(suffix.strip() or "\0") else base + suffix
            rows.append(_sfr_from_elements(title, _definition(tid, base), elems, src, tid, ai))
        elif tpl["count_label"]:          # 업무 데이터 — 대상마다 요구사항 1개
            for k, nm in enumerate(names, 1):
                rows.append(_sfr_from_elements(nm if nm.endswith("관리") else f"{nm} 관리", _definition(tid, nm),
                                               per(nm, k) + (once if k == 1 else []), src, tid, ai))
        else:
            suffix, kw = AI_SUFFIX.get(tid, ("", ""))
            title = base if (not suffix or (kw and re.search(kw, base))) else base + suffix
            rows.append(_sfr_from_elements(title, _definition(tid, base), _fp_elements(tpl, base), src, tid, ai))
    return rows


_GENERIC = {"등록", "수정", "삭제", "조회", "결과", "관리", "데이터", "정보", "화면", "요청", "확정", "출력", "리포트", "이력"}


def _bigrams(s: str) -> set[str]:
    s = re.sub(r"\([^)]*\)", " ", s)
    toks = [t for t in re.split(r"[\s·,/()\-]+", s) if t]
    out = set()
    for t in toks:
        if t in _GENERIC:
            continue
        out |= {t[i:i + 2] for i in range(len(t) - 1)} - _GENERIC
    return out


def _split_sub(fns: list[dict]) -> "OrderedDict[str, list]":
    """서브시스템을 데이터 기능(ILF) 기준 Level 3 묶음으로 나눈다. 외부 연계(EIF)는 별도 묶음."""
    ilfs = [f for f in fns if f["type"] == "ILF"]
    groups: "OrderedDict[str, list]" = OrderedDict((f["name"], [f]) for f in ilfs)
    link_key = "외부 데이터 연계"
    for f in fns:
        if f["type"] == "ILF":
            continue
        if f["type"] == "EIF" or (f["type"] == "EI" and re.search(r"수집|적재|연계$", f["name"])):
            groups.setdefault(link_key, []).append(f)
            continue
        bg = _bigrams(f["name"])
        best, score = None, 0
        for a in ilfs:
            s = len(bg & _bigrams(a["name"]))
            if s > score:
                best, score = a["name"], s
        groups.setdefault(best if score >= 1 else "기타 기능", []).append(f)
    # 트랜잭션 없는 데이터 기능은 가장 가까운 묶음의 관리 데이터로 붙인다(활동 없는 요구사항을 만들지 않음)
    for k in [k for k, v in groups.items() if all(x["type"] in ("ILF", "EIF") for x in v) and k != link_key]:
        orphan = groups.pop(k)
        tgt = max(groups, key=lambda g: len(_bigrams(k) & _bigrams(g)), default=None) if groups else None
        if tgt is None:
            groups[k] = orphan
        else:
            groups[tgt] = groups[tgt] + orphan
    # 항목 1개짜리 '기타'·EI 없는 '외부 연계' 묶음은 가장 가까운 묶음에 합친다(활동 없는 요구사항 방지)
    def _tiny(k, v):
        return (k == "기타 기능" and len(v) <= 1) or (k == link_key and not any(x["type"] == "EI" for x in v))
    for k in [k for k, v in groups.items() if _tiny(k, v)]:
        if len(groups) == 1:
            break
        part = groups.pop(k)
        names = " ".join(x["name"] for x in part)
        tgt = max(groups, key=lambda g: (len(_bigrams(names) & _bigrams(g + " " + " ".join(x["name"] for x in groups[g])))))
        groups[tgt] = groups[tgt] + part
    return groups


def sfr_from_budget(project: dict) -> list[dict]:
    """ai-budget 프로젝트 fp.functions → SFR. 서브시스템(Level 2)이 크면(7개 이상) 데이터 기능 기준 Level 3로 나눈다."""
    funcs = (project.get("fp") or {}).get("functions") or []
    if not funcs:
        raise DraftError("budget_project.fp.functions가 비어 있습니다")
    groups: "OrderedDict[str, list]" = OrderedDict()
    for fn in funcs:
        groups.setdefault(fn.get("sub") or "기타", []).append(fn)
    rows = []
    ai_words = re.compile(r"AI|인공지능|LLM|답변|요약|검토|추천|예측|매칭|임베딩|유사")
    plan = project.get("project", {}).get("plan_source") or ""
    for sub, fns in groups.items():
        subname = re.sub(r"^[A-Z0-9]+[.)]\s*", "", sub)
        parts = _split_sub(fns) if len(fns) >= 7 else OrderedDict({subname: fns})
        for anchor, part in parts.items():
            elems = [{"type": f["type"], "qty": int(f.get("qty", 1)), "name": f["name"]} for f in part]
            if len(parts) == 1:
                name = subname
            else:
                core = re.sub(r"\([^)]*\)", "", anchor).strip()
                name = f"{subname} > {core}" + ("" if core.endswith(("연계", "기능", "관리")) else " 관리")
            srcs = sorted({str(f.get("src", "")).strip() for f in part if f.get("src")})
            ai = bool(ai_words.search(" ".join(f["name"] for f in part)))
            rows.append(_sfr_from_elements(name, f"{name} 기능(예산 기능목록 서브시스템 '{sub}')", elems,
                                           f"예산 프로젝트 {plan}" + (" / " + "; ".join(srcs)[:200] if srcs else ""),
                                           "budget", ai))
    return rows


# ---------------------------------------------------------------- 조립
def _fill_targets(text: str, targets: dict) -> str:
    def rep(m):
        t = targets.get(m.group(1))
        if not t:
            return m.group(0)
        return f"[{t['label']}: {t['ref'] or '○○'} — 확인필요]"
    return re.sub(r"\{(\w+)\}", rep, text)


OVERRIDE_FIELDS = {"name", "definition", "details", "details_add", "acceptance", "deliverables", "input", "output", "confirm", "remove"}


def apply_overrides(rows: list[dict], overrides: dict | None) -> list[dict]:
    """담당자 수정·확정 반영. {req_id: {confirm: true, acceptance: '...', details_add: [...], remove: true ...}}"""
    if not overrides:
        return []
    by = {r["req_id"]: r for r in rows}
    log = []
    for rid, ch in overrides.items():
        if rid not in by:
            raise DraftError(f"overrides의 고유번호가 초안에 없습니다: {rid}")
        bad = set(ch) - OVERRIDE_FIELDS
        if bad:
            raise DraftError(f"overrides에 쓸 수 없는 항목: {sorted(bad)} (허용: {sorted(OVERRIDE_FIELDS)})")
        r = by[rid]
        if ch.get("remove"):
            r["status"] = "삭제"
            log.append({"req_id": rid, "change": "삭제"})
            continue
        for k in ("name", "definition", "acceptance", "deliverables", "input", "output"):
            if k in ch:
                r[k] = str(ch[k])
        if "details" in ch:
            r["details"] = [str(x) for x in ch["details"]]
        if "details_add" in ch:
            r["details"] = r["details"] + [str(x) for x in ch["details_add"]]
        if ch.get("confirm"):
            r["status"] = "확정"
            for t in r.get("targets", []):
                t["status"] = "확정"
        elif any(k in ch for k in ("name", "definition", "details", "details_add", "acceptance")):
            r["status"] = "수정"
        r.setdefault("source", "")
        log.append({"req_id": rid, "change": sorted(k for k in ch if k != "confirm") or ["확정"]})
    return log


def draft_requirements(features: list[dict] | None = None, context: dict | None = None,
                       budget_project: dict | None = None, overrides: dict | None = None) -> dict:
    context = dict(context or {})
    features = list(features or [])
    if not features and not budget_project:
        raise DraftError("features 또는 budget_project 중 하나는 있어야 합니다")
    ptype = context.get("project_type")
    trig, questions, inferred = resolve_context(context, features, budget_project)
    if ptype is None:
        questions.insert(0, {"key": "project_type", "question": QUESTIONS["project_type"]})
        ptype = "신규개발"
        inferred.append({"key": "project_type", "value": ptype, "from": "미입력 — 신규개발로 가정(질문 참고)"})
    elif ptype not in PROJECT_TYPES:
        raise DraftError(f"project_type은 {PROJECT_TYPES} 중 하나여야 합니다: {ptype}")

    T = templates()
    targets = {k: dict(v) for k, v in T["targets"].items()}
    grade = context.get("system_grade")
    if grade is None:
        grade = "A2" if trig.get("public_facing") else "A4"
        inferred.append({"key": "system_grade", "value": grade,
                         "from": "미입력 — 대국민 제공이면 A2, 내부 업무용이면 A4로 가정(질문 참고)"})
        questions.append({"key": "system_grade", "question": QUESTIONS["system_grade"]})
    elif grade not in T["grade_targets"] or grade.startswith("_"):
        raise DraftError(f"system_grade는 A1~A4 중 하나여야 합니다: {grade}")
    g = T["grade_targets"][grade]
    src = f"정보시스템 {grade}등급({g['label']}) 기준 — {T['grade_targets']['_basis']}"
    targets["availability"].update(ref=g["availability"], basis=src)
    targets["rto"].update(ref=g["rto"], basis=src)
    targets["cloud_sla"].update(ref=f"시스템 가용성 목표({g['availability']}) 이상 — 상용 표준 SLA 일반 99.5%·고가용 99.95% 중 선택",
                                basis=src + " / 공공AI지원 템플릿 CSR-004")
    rows: list[dict] = []
    if ptype in ("신규개발", "고도화"):
        rows += sfr_from_budget(budget_project) if budget_project else sfr_from_features(features)
    for t in T["templates"]:
        if not _when_ok(t["when"], ptype, trig):
            continue
        tg = [dict(key=k, **targets[k]) for k in t.get("targets", [])]
        rows.append({
            "category": t["category"], "name": t["name"], "definition": t["definition"],
            "details": [_fill_targets(d, targets) for d in t["details"]],
            "input": t.get("input", "-"), "output": t.get("output", "-"), "deliverables": t["deliverables"],
            "related_tpl": t.get("related", []), "source": "표준 문안 " + t["id"], "template_id": t["id"],
            "targets": [{"metric": x["label"], "reference": x["ref"], "basis": x["basis"], "status": "확인필요"} for x in tg],
            "status": "확인필요" if tg else "초안", "basis": t["basis"], "ai": t["id"].startswith(("SFR-AI", "PER-AI", "TER-AI", "TER-RED", "SER-AI", "QUR-AI", "COR-AI", "COR-HIGH", "PMR-MODEL", "PMR-TOKEN", "PSR-AI", "MPR-AI", "CNR-AI", "DAR-AI", "DAR-RAG", "DAR-TRAIN", "CLD-COST", "INR-AIUI", "SFR-GOVBASE", "SFR-FALLBACK", "SER-DATAGRADE", "PER-SEARCH", "PER-ML", "DAR-ML", "TER-ML", "PMR-ML")),
        })

    # 번호 부여: 분류 순서 → 생성 순서
    rows.sort(key=lambda r: CATEGORY_ORDER.index(r["category"]))
    counters: dict[str, int] = {}
    tpl_to_id: dict[str, str] = {}
    for r in rows:
        counters[r["category"]] = counters.get(r["category"], 0) + 1
        r["req_id"] = f"{r['category']}-{counters[r['category']]:03d}"
        tpl_to_id.setdefault(r["template_id"], r["req_id"])
    for r in rows:
        r["related"] = [tpl_to_id[x] for x in r.pop("related_tpl") if x in tpl_to_id and tpl_to_id[x] != r["req_id"]]
        acc = [f"{t['metric']}: {t['reference'] or '○○'}" for t in r.get("targets", [])]
        if acc:
            r["acceptance"] = " / ".join(acc) + " (확인필요)"
        elif r.get("fp"):
            perf = [x for x in r["related"] if x.startswith(("PER", "TER"))]
            r["acceptance"] = ("세부내용의 모든 활동이 인수 시험 케이스를 통과" +
                               (f"하고 {', '.join(perf)}의 목표를 충족" if perf else ""))
        else:
            r["acceptance"] = ""

    change_log = apply_overrides(rows, overrides)
    removed = {r["req_id"] for r in rows if r["status"] == "삭제"}
    rows = [r for r in rows if r["req_id"] not in removed]
    counters = {}
    for r in rows:
        counters[r["category"]] = counters.get(r["category"], 0) + 1
    names = category_names()
    summary = [{"code": c, "name": names[c]["name"], "name_en": names[c]["name_en"], "id_rule": f"{c}-000",
                "count": counters[c]} for c in CATEGORY_ORDER if counters.get(c)]
    fp_trace = [{"req_id": r["req_id"], "name": r["name"], "type": e["type"], "qty": e["qty"], "function": e["name"]}
                for r in rows if r.get("fp") for e in r["fp"]]
    fp_totals = {}
    for x in fp_trace:
        fp_totals[x["type"]] = fp_totals.get(x["type"], 0) + x["qty"]

    col = COLUMN[ptype]
    need = [c for c, v in standards()["applicability_by_project_type"]["matrix"].items() if v[col] == "R"]
    missing = [c for c in need if not counters.get(c)]
    canon = json.dumps({"tpl_version": T["_meta"]["version"], "features": features, "context": context,
                        "budget": bool(budget_project), "overrides": overrides or {},
                        "budget_fp": (budget_project or {}).get("fp", {}).get("functions")}, ensure_ascii=False, sort_keys=True)
    to_confirm = [{"req_id": r["req_id"], "metric": t["metric"], "reference": t["reference"], "basis": t["basis"]}
                  for r in rows for t in r.get("targets", []) if t["status"] != "확정"]
    sel = (budget_project or {}).get("selection_id") if budget_project else selection_id(features, catalog()["version"])
    return {
        "draft_id": "RFP-" + hashlib.sha256(canon.encode()).hexdigest()[:12],
        # ai-budget-mcp와 맞춰 보는 번호: 같은 기능 선택이면 두 서버가 같은 selection_id를 낸다
        "selection_id": sel, "budget_draft_id": (budget_project or {}).get("draft_id"),
        "project_type": ptype, "system_grade": grade, "triggers": trig, "inferred": inferred,
        "questions": questions, "to_confirm": to_confirm,
        "summary_table": summary, "requirements": rows,
        "fp_trace": fp_trace, "fp_totals": fp_totals, "changes": change_log,
        "coverage": {"required_categories": need, "missing": missing},
        "notice": ("SaaS 구매형: 디지털서비스로 선정된 SaaS는 수의계약·카탈로그 계약으로 살 수 있어(행안부 클라우드 이용 고시 제5조②) "
                   "SW 개발사업 제안요청서 대신 구매 규격서로 쓰일 수 있습니다. 개발 전용 요구사항은 뺐습니다. " if trig.get("saas") else "") +
                  (f"분야({context.get('domain')}) 특화 법령은 이 서버에 아직 반영되지 않았습니다 — 소관 부처 규정을 따로 검토해야 합니다. "
                   if trig.get("domain_uncovered") else "") +
                  "담당자 검토용 초안입니다. 목표값은 수집 RFP 관찰값을 참고로 넣은 것이며 발주기관이 확정해야 합니다. "
                  "요구사항 출처 열은 내부 관리용으로, 공개 제안요청서에서는 빼야 합니다(별표2 §3).",
    }
