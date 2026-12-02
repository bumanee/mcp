"""상세 요구사항 점검 — rfp_standards.review_rules를 자동 지표로 옮긴 것.

점수(100) = 형식 20 + 분류 완결성 15 + 핵심 상세화 25 + 측정 가능성 15 + 법제도 반영 15 + AI 특화 10
(2단계 NIA RFP 45건 채점기와 같은 배점 — 결과를 그 분포와 비교할 수 있다)
"""
from __future__ import annotations

import re
import statistics
from collections import Counter

from .data import standards
from .parse import STD, parse

COL = {"신규개발": 0, "고도화": 0, "유지관리": 1, "ISP": 2}
EXT_PREFIX = {"CSR": "CLD", "CCR": "CLD", "CMR": "CLD"}
VERBS = r"수신|적재|등록|수정|삭제|조회|검색|출력|다운로드|업로드|저장|생성|승인|반려|목록|발송|알림|추출|변환|연계|표시|입력|선택|필터|정렬|편집|관리 기능|인증|로그"
NUM_TARGET = r"\d+(\.\d+)?\s*(초|ms|밀리초|%|％|명|건|TPS|tps|시간|분|MB|GB|TB|회|개|점|배)"
CONCEPT_ONLY = r"체계\s?(를\s?)?(마련|구축)|방안\s?(을\s?)?(제시|마련)|지원(하여야|해야)\s?함|고려하여"
LEGAL = {
    "기술적용계획표": r"기술\s?적용\s?계획",
    "SW 개발보안": r"개발\s?보안|시큐어\s?코딩|보안약점",
    "표준산출물·산출물": r"표준\s?산출물|산출물",
    "과업심의·과업변경": r"과업\s?심의|과업\s?변경",
    "적정 사업기간": r"적정\s?사업\s?기간",
    "하도급": r"하도급",
    "수행장소": r"작업\s?장소|수행\s?장소|사업수행\s?장소|원격지",
    "웹 접근성·호환성": r"웹\s?접근성|호환성",
    "개인정보": r"개인정보",
}
# 사업유형별 적용 범위(없으면 전 유형). 근거: 적정 사업기간은 'SW 개발사업'(과기정통부 지침 제10조),
# 웹 표준·접근성은 구축(행안부 지침 제7조의2), 개발보안은 신규개발·유지관리 변경분(행안부 지침 제50조②)
LEGAL_TYPES = {
    "적정 사업기간": ("신규개발", "고도화"),
    "웹 접근성·호환성": ("신규개발", "고도화"),
    "SW 개발보안": ("신규개발", "고도화", "유지관리"),
    "수행장소": ("신규개발", "고도화", "ISP"),
}
# SaaS 구매형은 개발 용역이 아니므로 개발 전용 명시 사항은 점검하지 않는다(행안부 클라우드 이용 고시 제5조②)
SAAS_EXEMPT = {"적정 사업기간", "하도급", "수행장소", "SW 개발보안"}
AI_ITEMS = {
    "환각 대응": (r"환각|할루시네이션|hallucination", "QUR-AI(환각률·근거 일치율)"),
    "AI 성능 지표": (r"정확도|정답률|F1|BLEU|ROUGE|재현율|정밀도|mAP|Recall|Precision|인식률", "PER-AIACC·PER-MLACC"),
    "편향·윤리": (r"편향|윤리", "DAR-AISET·DAR-MLSET(편향 점검)"),
    "AI 고지·표시": (r"(생성형|AI|인공지능).{0,20}(표시|고지|워터마크)", "SFR-AINOTICE(기본법 제31조)"),
    "프롬프트 보안·가드레일": (r"프롬프트\s?인젝션|가드레일|탈옥|입출력\s?필터|유해\s?(질의|응답|콘텐츠)", "SER-AIGUARD"),
    "RAG·벡터DB": (r"RAG|벡터|임베딩|검색\s?증강", "DAR-RAG·PER-SEARCH"),
    "데이터 보안등급": (r"N2SF|망\s?보안\s?체계|C\s?/\s?S\s?/\s?O|기밀.{0,5}민감.{0,5}공개", "SER-DATAGRADE"),
    "AI 기본법": (r"인공지능\s?기본법|AI\s?기본법|인공지능 발전과 신뢰", "COR-AIACT"),
    "모델 운영·갱신": (r"(모델|LLM).{0,15}(업데이트|재학습|버전|교체|모니터링)", "PMR-MODEL·PMR-MLOPS"),
    "AI 성과지표": (r"성과\s?지표|KPI|성과\s?관리", "PMR(AI 성과지표 체계)"),
    # 비생성형(분류·예측·OCR·유사도) 모델 전용
    "학습·평가 데이터 분리": (r"(학습|검증|평가).{0,10}(데이터|세트|셋).{0,40}(분리|누수|검수)|평가\s?셋.{0,30}(검수|승인)", "DAR-MLSET"),
    "라벨링 품질": (r"라벨링.{0,30}(기준|검수|일치)", "DAR-MLSET·DAR-TRAIN"),
    "기존 대비 개선·비교": (r"기존.{0,15}(대비|비교)|개선율|같은 평가셋", "PER-MLACC·PMR-MLOPS"),
    "임계값·오류 분석": (r"임계값|오류\s?(사례|유형)|오탐|누락\s?(률|건)", "TER-ML"),
}
# 사업 성격별 점검 항목 — 생성형은 종전 10개 그대로(NIA RFP 채점기와 상관 유지)
AI_COMMON = ["AI 성능 지표", "편향·윤리", "AI 기본법", "모델 운영·갱신", "AI 성과지표"]
AI_GEN = AI_COMMON + ["환각 대응", "AI 고지·표시", "프롬프트 보안·가드레일", "RAG·벡터DB", "데이터 보안등급"]
AI_ML = AI_COMMON + ["학습·평가 데이터 분리", "라벨링 품질", "기존 대비 개선·비교", "임계값·오류 분석"]
ML_EVIDENCE = r"OCR|광학\s?문자|분류\s?모델|예측\s?모델|머신\s?러닝|기계\s?학습|딥\s?러닝|이미지\s?인식|객체\s?탐지|인식률"


def _s(v) -> str:
    if v is None:
        return ""
    if isinstance(v, list):
        return " ".join(_s(x) for x in v)
    return str(v)


def normalize(reqs: list[dict]) -> list[dict]:
    out = []
    for r in reqs:
        rid = _s(r.get("req_id"))
        m = re.match(r"([A-Z]{2,4})", rid)
        prefix = m.group(1) if m else ""
        cat = r.get("cat") or r.get("category") or prefix
        cat = EXT_PREFIX.get(prefix, cat)
        out.append({"req_id": rid, "cat": cat, "prefix": prefix, "name": _s(r.get("name")),
                    "definition": _s(r.get("definition")), "details": _s(r.get("details")),
                    "deliverables": _s(r.get("deliverables")), "related": _s(r.get("related")),
                    "input": _s(r.get("input")).strip("- "), "output": _s(r.get("output")).strip("- "),
                    "acceptance": _s(r.get("acceptance")), "source": _s(r.get("source"))})
    return out


def _share(xs):
    return sum(xs) / len(xs) if xs else 0.0


def _lv4(d):
    return len(set(re.findall(VERBS, d or "")))


def review(requirements: list[dict] | None = None, text: str | None = None, project_type: str = "신규개발",
           generative: bool | None = None, public_version: bool = False, ml: bool | None = None,
           saas: bool = False, rag: bool | None = None, public_facing: bool | None = None) -> dict:
    if project_type not in COL:
        raise ValueError(f"project_type은 {tuple(COL)} 중 하나여야 합니다")
    if requirements is None:
        if not text:
            raise ValueError("requirements 또는 text가 필요합니다")
        requirements = parse(text)
    R = normalize(requirements)
    full = text or " ".join(" ".join(r.values()) for r in R)
    cats = Counter(r["cat"] for r in R)
    findings, s, ev = [], {}, {}

    def find(rule, sev, msg, ids=None, fix=None):
        findings.append({"rule": rule, "severity": sev, "message": msg, "req_ids": (ids or [])[:30], "suggestion": fix})

    # 1 형식(20)
    if R:
        incomplete = [r["req_id"] for r in R if not (len(r["name"]) >= 2 and len(r["definition"]) > 5 and len(r["details"]) > 5)]
        ids = [r["req_id"] for r in R]
        dup = sorted({i for i in ids if ids.count(i) > 1})
        badfmt = [i for i in ids if not re.fullmatch(r"[A-Z]{2,4}-\d{2,4}", i)]
        extra = _share([bool(r["deliverables"]) for r in R]) * 0.6 + _share([bool(r["related"].strip("- ")) for r in R]) * 0.4
        s["형식"] = 10 * (1 - len(incomplete) / len(R)) + 5 * (1 - len(set(dup)) / len(R)) + 5 * extra
        ev["형식"] = f"작성표 {len(R)}개, 필수항목 미비 {len(incomplete)}개, 중복 ID {len(dup)}개"
        if incomplete:
            find("F01", "높음", "별지6 필수 항목(명칭·정의·세부내용)이 비어 있음", incomplete, "정의 1문장과 세부내용(활동·조건·기준)을 채우세요")
        if dup or badfmt:
            find("F02", "중간", "고유번호 중복 또는 형식 오류", dup + badfmt, "분류 약어-일련번호(예: SFR-001)로 정리")
        if public_version and any(r["source"] for r in R):
            find("F03", "중간", "공개본에 요구사항 출처가 들어 있음(별표2 §3: 제안요청서에는 명시하지 않음)", [r["req_id"] for r in R if r["source"]])
    else:
        s["형식"], ev["형식"] = 0, "별지6 작성표 형식 요구사항 없음(서술형)"
        find("F01", "높음", "별지6 작성표 형식의 요구사항이 없음", fix="과기정통부 지침 제11조①에 따라 별표2·별지6으로 상세화")

    # 2 분류 완결성(15)
    col = COL[project_type]
    need = [c for c, row in standards()["applicability_by_project_type"]["matrix"].items() if row[col] == "R"]
    have = [c for c in need if cats.get(c)]
    s["분류"] = 15 * len(have) / len(need)
    miss = sorted(set(need) - set(have))
    ev["분류"] = f"필수 {len(need)}개 중 {len(have)}개" + (f", 누락 {miss}" if miss else "")
    if miss:
        find("C01", "높음", f"사업유형({project_type}) 필수 분류 누락: {', '.join(miss)}", fix="draft_requirements로 해당 분류 표준 문안을 받아 보완")

    # 3 핵심 상세화(25)
    core = {"신규개발": "SFR", "고도화": "SFR", "ISP": "CNR", "유지관리": "MPR"}[project_type]
    if core == "SFR" and cats.get("DAR", 0) > cats.get("SFR", 0) * 2:
        core = "DAR"
    C = [r for r in R if r["cat"] == core]
    if C:
        dl = [len(r["details"]) for r in C]
        def _deep_nonfunc(d):  # 의무 문장 4개 이상 + 200자, 또는 300자 이상
            return len(d) >= 300 or (len(re.findall(r"하여야\s?함|해야\s?함|할 것", d)) >= 4 and len(d) >= 200)
        shallow = [r["req_id"] for r in C if (_lv4(r["details"]) < 3 if core == "SFR" else not _deep_nonfunc(r["details"]))]
        deep = 1 - len(shallow) / len(C)
        length = min(statistics.median(dl) / 500, 1)
        noio = [r["req_id"] for r in C if not (r["input"] or r["output"] or re.search(r"입력|출력|항목|화면", r["details"]))]
        nolink = [r["req_id"] for r in C if not re.search(r"DAR|INR|PER|SER|COR", r["related"])]
        s["상세화"] = 10 * deep + 5 * length + 5 * (1 - len(noio) / len(C)) + 5 * (1 - len(nolink) / len(C))
        ev["상세화"] = f"{core} {len(C)}개, 활동단위 미달 {len(shallow)}개, 세부내용 중앙값 {statistics.median(dl):.0f}자"
        if shallow:
            find("S01", "높음", f"{core} 세부내용이 활동 단위(등록·수정·삭제·조회 등, Level 4)까지 내려가지 않음" if core == "SFR"
                 else f"{core} 세부내용이 짧음(300자 미만)", shallow, "기능점수(간이법)로 셀 수 있게 입력·조회·출력 활동을 나열")
        if core == "SFR" and noio:
            find("S02", "중간", "입력·출력 정보가 없는 기능 요구사항", noio, "입력 정보·출력 정보를 적으면 FP 산정과 검수가 쉬워짐")
        if core == "SFR" and nolink:
            find("S03", "중간", "관련 데이터·인터페이스 요구사항이 연결되지 않은 기능 요구사항", nolink, "관련 요구사항에 DAR/INR 번호 기재")
        concept = [r["req_id"] for r in C if core == "SFR" and re.search(CONCEPT_ONLY, r["details"]) and _lv4(r["details"]) < 2]
        if concept:
            find("S04", "중간", "동작 기능 없이 개념·방향만 쓴 기능 요구사항", concept, "'무엇을 등록·조회·출력하는가'로 다시 쓰기")
    else:
        s["상세화"], ev["상세화"] = 0, f"{core} 요구사항 없음"

    # 4 측정 가능성(15)
    P = [r for r in R if r["cat"] == "PER"]
    Q = [r for r in R if r["cat"] == "QUR"]
    pn_miss = [r["req_id"] for r in P if not re.search(NUM_TARGET, r["details"] + r["acceptance"])]
    qn_miss = [r["req_id"] for r in Q if not re.search(NUM_TARGET, r["details"] + r["acceptance"])]
    pn = 1 - len(pn_miss) / len(P) if P else 0
    qn = 1 - len(qn_miss) / len(Q) if Q else 0
    acc = bool(re.search(r"검증\s?기준|수용\s?기준|인수\s?기준|측정\s?방법|측정\s?방안|측정하여야|측정은", full)) or any(r["acceptance"] for r in R)
    s["측정"] = 8 * pn + 4 * qn + 3 * acc
    ev["측정"] = f"PER {len(P)}개 중 수치목표 {pn:.0%}, QUR {len(Q)}개 중 {qn:.0%}, 측정기준 {'있음' if acc else '없음'}"
    if pn_miss:
        find("P01", "높음", "수치 목표가 없는 성능 요구사항(목표 설정을 제안사에 넘기는 형태 포함)", pn_miss, "목표값·측정 조건·예외를 발주기관이 정해 기재")
    if qn_miss:
        find("Q01", "중간", "정량 목표가 없는 품질 요구사항", qn_miss, "측정 방법과 목표값을 수치로 기재")

    # 5 법제도(15)
    legal = {k: p for k, p in LEGAL.items() if project_type in LEGAL_TYPES.get(k, COL)
             and not (saas and k in SAAS_EXEMPT)}
    hit = [k for k, p in legal.items() if re.search(p, full)]
    s["법제도"] = 15 * len(hit) / len(legal)
    lmiss = [k for k in legal if k not in hit]
    ev["법제도"] = f"{len(hit)}/{len(legal)}" + (f", 미반영 {lmiss}" if lmiss else "")
    if lmiss:
        find("L01", "중간", f"행안부 지침 제16조② 등 필수 명시 사항 미반영: {', '.join(lmiss)}", fix="get_rfp_standards('rfp_must_state') 참고")
    if re.search(r"\b(?:\d{1,3}\.){3}\d{1,3}\b", full):
        find("L02", "높음", "IP 주소 형태 문자열이 있음 — 행안부 지침 제17조(공개 제외 대상) 확인")

    # 기타 규칙
    if re.search(r"투입\s?인력.{0,40}(\d+\s?명|M/M|MM|투입\s?기간)", full) and core == "SFR":
        find("M01", "확인", "투입인력 수·기간 표현 — FP·SLA 방식 사업이면 요구 불가(과기정통부 지침 제11조③)")
    sec_people = [r["req_id"] for r in R if r["cat"] == "SER" and re.search(r"보안\s?서약|참여\s?인원|반출|사무실", r["name"] + r["details"][:200])]
    if sec_people:
        find("M02", "낮음", "수행자 준수사항(보안서약·반출 등)이 보안 요구사항(SER)에 있음 — 실무가이드는 PMR로 분류", sec_people)
    E = [r for r in R if r["cat"] == "ECR"]
    if E and not re.search(r"직접\s?구매|상용\s?SW|상용\s?소프트웨어", " ".join(r["details"] for r in E)):
        find("E01", "중간", "장비구성 요구사항에 상용SW 직접구매 대상 여부가 없음", [r["req_id"] for r in E][:3], "소프트웨어 진흥법 제54조② 직접구매 대상 여부 명시")

    # 6 AI(10)
    reqtext = " ".join(r["details"] + " " + r["name"] for r in R) or full
    if generative is None:
        generative = bool(re.search(r"생성형|LLM|거대언어|챗봇|RAG|에이전트", full))
    if ml is None:
        ml = not generative and bool(re.search(ML_EVIDENCE, full))
    # 생성형+비생성형 혼합은 두 목록의 합, 비생성형만이면 ML 목록, 그 밖(생성형·AI 아님)은 종전 목록
    items = (list(dict.fromkeys(AI_GEN + AI_ML)) if generative and ml else AI_ML if ml else AI_GEN)
    # 초안 점검처럼 조건을 아는 경우: RAG가 없으면 RAG 항목, 내부 전용이면 고지·표시 항목(시행령 제23조④2 예외)은 빼고 본다
    if rag is False:
        items = [k for k in items if k != "RAG·벡터DB"]
    if public_facing is False:
        items = [k for k in items if k != "AI 고지·표시"]
    ai_hit = [k for k in items if re.search(AI_ITEMS[k][0], reqtext, re.I)]
    s["AI"] = 10 * len(ai_hit) / len(items)
    ev["AI"] = ("[비생성형 기준] " if ml and not generative else "[생성형+비생성형 기준] " if ml else "") + (", ".join(ai_hit) or "없음")
    if generative or ml:
        gaps = [(k, AI_ITEMS[k][1]) for k in items if k not in ai_hit]
        if gaps:
            kind = "생성형·비생성형 AI" if generative and ml else "생성형 AI" if generative else "AI 모델(분류·예측·인식)"
            find("AI", "중간", f"{kind} 사업인데 빠진 AI 항목: " + ", ".join(k for k, _ in gaps),
                 fix="표준 문안: " + "; ".join(f for _, f in gaps))

    total = round(sum(s.values()), 1)
    grade = "우수" if total >= 75 else "양호" if total >= 60 else "미흡" if R else "서술형"
    order = {"높음": 0, "중간": 1, "확인": 2, "낮음": 3}
    findings.sort(key=lambda f: order[f["severity"]])
    return {"total": total, "grade": grade, "scores": {k: round(v, 1) for k, v in s.items()}, "evidence": ev,
            "findings": findings, "n_requirements": len(R), "categories": dict(cats),
            "benchmark": "NIA AI RFP 45건(2025.11~2026.11) 기준: 우수(75+) 9건, 구축형 중앙값 69.7점"}
