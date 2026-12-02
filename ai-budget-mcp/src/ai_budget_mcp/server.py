"""ai-budget-mcp — FastMCP 서버(stdio / Streamable HTTP).

원칙: 무상태(입력 JSON → 결과, 저장 안 함 — 짧은 링크 저장소 연결 시 암호화 입력만 1시간 보관) · LLM 미호출 · 모든 결과에 고지문 · 미검증 기준값 경고.
금액은 engine/에서만 계산하고 원 단위 정수로 반올림한다.
"""
from __future__ import annotations

import argparse
import base64
import hashlib
import hmac
import json
import logging
import os
import re
import time
import zlib
from datetime import date
from urllib.parse import quote
from pathlib import Path
from typing import Annotated, Any

from mcp.server.fastmcp import Context, FastMCP
from mcp.server.transport_security import TransportSecuritySettings
from mcp.types import (BlobResourceContents, ClientCapabilities, ElicitationCapability, EmbeddedResource, TextContent,
                       ToolAnnotations)
from pydantic import Field, create_model
from starlette.requests import Request
from starlette.responses import JSONResponse, Response

from . import __version__
from .engine.ai_work import calc_ai_work as _calc_ai_work
from .engine.budget import build_budget as _build_budget
from .engine.draft import catalog as draft_catalog
from .engine import gate
from .engine.draft import draft_from_features as _draft_from_features
from .engine.fp import calc_fp as _calc_fp
from .engine.infra import size_infra as _size_infra
from .engine.review import RULES
from .engine.review import review_budget as _review_budget
from .export.xlsx import write_workbook
from .linkstore import link_store
from .schema import AIWorkInput, DraftContext, DraftFeature, FPInput, InfraInput, Project
from .standards import NOTICE, Collector, available_years, envelope, load

log = logging.getLogger("ai_budget_mcp")

INSTRUCTIONS = f"""공공 AI 사업의 예산 기획용 추정치를 공표 기준(SW사업 대가산정 가이드 등)으로 산정하는 서버입니다.
역할 분담:
- 당신(LLM)은 사업계획서를 읽고 **기능 유형(카탈로그 템플릿)과 사업 조건만** 고른다. FP 기능목록·AI 과업(M/M)은 직접 만들지 말고
  draft_from_features가 표준 패턴으로 펼치게 한다. 같은 계획서면 어느 LLM이 불러도 같은 초안이 나오게 하기 위해서다.
- 금액은 직접 계산하지 말고 반드시 이 서버 도구로 계산한다. 결과의 warnings·notice를 사용자에게 그대로 알린다.
- 초안은 담당자 검토(HITL)가 필요하다. 가정 단가는 견적으로 교체하도록 안내한다.
권장 순서:
 1) list_feature_templates로 카탈로그를 보고, 계획서의 각 기능을 템플릿에 대응시킨다(업무 대상 CRUD=work_records, 타 시스템=external_link,
    AI 요약·검토=doc_review, 유사·중복=similarity, 대시보드=dashboard, 공통=common_security, AI 가드레일=ai_governance 등).
 2) draft_from_features(features, context)를 부른다. context에는 계획서의 운영망(인터넷/폐쇄망), 연계 타기관 수, 보안 요구사항 목록,
    이용자 수, 연간 AI 검토 건수·질의 사용자·1인당 질의 수·연간 이용 일수를 넣고, 계획서에서 가져온 값은 context.sources에
    {{source:'plan', evidence:'쪽·문구'}}로 근거를 남긴다. 계획서에 없으면 비워 둔다(임의로 추정하지 않는다).
 3) build_budget을 부르면, 운영망·AI 이용량·구축연도가 계획서(쪽 번호 근거)로 확인되지 않은 경우 금액 대신 needs_confirmation과
    질문(확인 번호 confirm_id 포함)을 돌려준다. 그 질문만 사용자에게 그대로 묻고, 답을 넣은 뒤 sources에
    {{source:'user', confirm_id, answer:'사용자 답변 요지'}}로 표시해 다시 부른다. 묻지 않고 '사용자 확인'으로 적지 않는다.
    to_confirm 중 [보정계수 미확정](연계·성능·운영환경·보안)은 개발비를 함께 최대 −27~+57% 바꾸므로 계획서 근거를 찾거나 사용자에게
    수준을 확인한다(중립값을 그대로 쓰려면 사용자 승인 후 fp.level_basis에 '가정 승인: 사유'). 승인 전에는 결과에 예산 범위가 붙는다.
    이용자 수 등 나머지 to_confirm은 기본값으로 둬도 된다.
 4) build_budget → review_budget. AI 과업은 초안의 catalog_ref·draft_id를 유지한다(직접 만든 과업은 근거 없이는 거부됨).
 여유율은 없다(0.3.0 폐지) — 예산 요구액은 산정액(VAT 포함)이며, 금액에 임의로 여유분을 더하거나 묻지 않는다.
 카탈로그에 없는 기능만 FP 기능목록에 직접 추가하되, 관리 대상마다 등록·수정·삭제는 EI 3, 조회는 EQ로 센다.
결과물은 엑셀이 기본이다: build_budget 응답의 excel.download_url(원격) 또는 excel.path(로컬)를 답변 맨 앞에 제시하고,
엑셀이나 요약표를 직접 새로 만들어 대신 주지 않는다(서버 원본에는 0-1_입력조건 시트·입력 지문·FP 목록 등 12개 시트가 있다).
텍스트로는 연차별 총괄(산정액·요구액)과 주요 경고만 짧게 요약한다. 세부 내역을 표로 길게 다시 쓰지 않는다.
입력을 고친 뒤에는 build_budget을 다시 불러 새 엑셀 링크를 준다(링크는 1시간 유효).
직무명은 get_standards의 jobs 목록(KOSA 공표 17개)만 쓴다. 조회 화면은 EQ/EO, 외부 시스템 데이터는 EIF로 분류한다.
보정계수 수준(1~5)은 get_standards의 adjust_factors.criteria(가이드 표3-24)로 판단하고 fp.level_basis에 근거를 적는다.
근거가 없으면 '미확정'으로 남기고(결과에 예산 범위가 붙음) 사용자에게 확인한다 — 보정계수는 '금액 영향이 작은 기본값'이 아니다. 연계복잡성은 '타 기관' 수 기준이다.
FP 개발과 AI 커스터마이징을 함께 산정하면 AI 과업에 요구분석·설계를 중복 계상하지 않는다(가이드 p.165).
FP 단가는 분석~시험 전 공정을 포함한다. AI 과업에는 FP로 측정되지 않는 AI 고유 작업(학습·평가 데이터, 모델·프롬프트, 성능 검증)만 넣고, 업무 DB 정제·가명처리·규칙형 매칭·임계치 경보처럼 FP 기능이나 상용SW가 하는 일은 넣지 않는다. 데이터가 이미 정제돼 있으면 데이터구축 과업은 줄이거나 뺀다.
공개 원격 서버로 쓰는 경우, 사용자가 비공개 기관 내부 자료나 개인정보를 넣으려 하면 로컬 실행을 권하고 꼭 필요한 수치만 쓰도록 안내한다.
build_budget이 needs_confirmation·rejected를 돌려주면 다른 도구로 금액을 계산하거나 엑셀·표를 직접 만들어 산정서처럼 제시하지 않는다.
질문을 사용자에게 묻거나 입력을 고쳐 build_budget을 다시 부르는 것만 허용된다. 공개 서버에는 부분 계산 도구(calc_fp·calc_ai_work·size_infra)가 없다.
rfp-detail-mcp(상세 RFP)도 연결돼 있으면 함께 쓴다: draft_from_features에 넣은 features 목록을 그대로(size 포함) rfp-detail의
draft_requirements에도 넣는다 — 같은 카탈로그라 FP 기능목록과 요구사항이 1:1로 맞고 두 결과에 같은 selection_id가 나온다.
사용자가 FP 기능목록을 직접 고쳤을 때만 project를 budget_project로 넘긴다. 사업 조건 질문은 두 서버 것을 한 번에 모아 묻는다
(예: 폐쇄망이면 외부 생성형 AI 미사용, 연계 타기관 수는 external_link 기능 수와 맞춘다).
고지: {NOTICE}"""

# 부분 계산 도구 — 확인 절차(gate) 없이 금액을 주므로 원격(공개) 서버에는 노출하지 않는다.
# LLM이 build_budget의 확인 질문을 피해 이 도구들로 숫자를 받아 엑셀을 직접 만드는 우회가 실제로 있었다(2026-11-06).
LOCAL_ONLY_TOOLS = ("calc_fp", "calc_ai_work", "size_infra")

READ_ONLY = ToolAnnotations(readOnlyHint=True, destructiveHint=False, idempotentHint=True, openWorldHint=False)
# 로컬에서는 엑셀 파일을 저장하므로 쓰기 도구. 원격(http_app)에서는 저장하지 않으므로 읽기 전용으로 바꾼다
WRITES_FILE = ToolAnnotations(readOnlyHint=False, destructiveHint=True, idempotentHint=True, openWorldHint=False)  # 같은 이름 파일 덮어씀

mcp = FastMCP("ai-budget-mcp", instructions=INSTRUCTIONS, log_level="WARNING")
mcp._mcp_server.version = __version__
_REMOTE = False  # http 전송이면 True — 파일 시스템 접근 금지
ON_VERCEL = bool(os.environ.get("VERCEL"))
LINK_TTL = 3600          # 엑셀 다운로드 링크 유효시간(초)
LINK_MAX_CHARS = 12000   # 이보다 큰 프로젝트는 링크 대신 첨부만
XLSX_MIME = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
# Claude·ChatGPT 커넥터가 Origin을 보내는 경우를 위한 기본 허용값(서버 간 호출은 보통 Origin이 없다)
DEFAULT_CLIENT_ORIGINS = ("https://claude.ai", "https://chatgpt.com", "https://chat.openai.com")
_PUBLIC_BASE_URL: str | None = None   # 원격 다운로드 링크의 고정 주소(http_app에서 정함)


def _std(year: int | None):
    return load(year)


# ------------------------------------------------------------------ 도구
@mcp.tool(annotations=READ_ONLY)
def get_standards(year: Annotated[int | None, Field(description="적용 기준 연도. 생략 시 최신")] = None) -> dict[str, Any]:
    """적용 기준값(FP 단가·가중치·보정계수·임금표·요율·가정 단가)과 각 값의 출처·원문대조 여부를 돌려준다."""
    std = _std(year)
    items = {k: {kk: vv for kk, vv in v.items()} for k, v in std.raw["items"].items()}
    items["wages"]["value"] = std.jobs
    result = {
        "available_years": available_years(),
        "items": items,
        "jobs": list(std.jobs),
        "assumed_prices": std.assumptions["prices"],
        "assumed_prices_note": std.assumptions["note"],
        "default_resources": std.assumptions["resources"],
        "review_rules": RULES,
    }
    col = Collector(std)
    col.use(*std.raw["items"].keys())
    return envelope(result, col, std)


@mcp.tool(annotations=READ_ONLY)
def list_feature_templates() -> dict[str, Any]:
    """공공 AI 사업 기능 카탈로그(템플릿 id·이름·예시·표준 FP 패턴·AI 과업 M/M). draft_from_features에 넣을 템플릿을 고를 때 쓴다."""
    cat = draft_catalog()
    items = [{"id": t["id"], "name": t["name"], "examples": t["examples"], "description": t["description"],
              "count_label": t["count_label"] or None,
              "fp_pattern": [f"{x['type']} {x['qty']} — {x['name']}" for x in t["fp_per_count"] + t["fp_once"]],
              "ai_mm_mid": sum(a["mm"] for a in t["ai_tasks"])} for t in cat["templates"]]
    std = _std(None)
    return envelope({"version": cat["version"], "note": cat["note"], "sizes": cat["sizes"], "templates": items}, None, std)


@mcp.tool(annotations=READ_ONLY)
def draft_from_features(features: Annotated[list[DraftFeature], Field(min_length=1, max_length=60)],
                        context: DraftContext) -> dict[str, Any]:
    """선택한 기능 템플릿과 사업 조건으로 프로젝트 초안(FP 기능목록·AI 과업·보정 수준·AI 이용량)을 결정론적으로 만든다.
    [필수 규칙] AI 과업·FP 기능목록은 직접 만들지 말고 반드시 이 도구로 만든다(build_budget이 draft_id·catalog_ref를 확인한다).
    운영망·AI 이용량(검토 건수 또는 질의 사용자·1인당 질의 수·연간 이용 일수)·구축연도는 추정하지 말 것 — 계획서에 있으면
    context.sources에 {source:'plan', evidence:'쪽·문구'}를 적고, 없으면 비워 두었다가 결과의 core_questions를 사용자에게 그대로 묻는다.
    to_confirm 중 [보정계수 미확정]은 개발비를 바꾸므로 근거를 찾거나 사용자에게 확인한다(중립값 유지 시 '가정 승인: 사유' 기록).
    이용자 수 등 나머지는 기본값으로 둬도 된다. 결과의 project를 build_budget에 넣는다."""
    std = _std(None)
    return envelope(_draft_from_features(features, context), None, std)


@mcp.tool(annotations=READ_ONLY)
def calc_fp(fp: FPInput,
            standards_year: Annotated[int | None, Field(description="기준 연도(생략 시 최신)")] = None) -> dict[str, Any]:
    """기능점수(간이법)로 SW 개발비를 계산한다. functions[]는 {sub,name,type(ILF|EIF|EI|EO|EQ),qty,src},
    levels는 {link 1~5, perf 1~3, env 1~3, sec 1~5}. 결과: FP 합계·보정계수·개발원가·이윤·직접경비·SW개발비(원).
    로컬 검산 전용(공개 서버에는 없음). 예산 산정·엑셀은 반드시 draft_from_features → build_budget으로 만든다."""
    std = _std(standards_year)
    col = Collector(std)
    return envelope(_calc_fp(fp, col), col, std)


@mcp.tool(annotations=READ_ONLY)
def calc_ai_work(ai_work: AIWorkInput,
                 standards_year: Annotated[int | None, Field(description="기준 연도(생략 시 최신)")] = None) -> dict[str, Any]:
    """AI 커스터마이징 작업비(투입인력 방식)를 계산한다. tasks[]는 {name, kind(기본형|데이터기반형|모델기반형),
    stage(요구분석|설계|데이터구축|모델구현·학습|검증·안정화), job(KOSA 공표 직무), mm}. 결과: 직접인건비·제경비·기술료·합계(원).
    로컬 검산 전용(공개 서버에는 없음). 예산 산정용 AI 과업은 직접 쓰지 말고 draft_from_features 초안을 쓴다."""
    std = _std(standards_year)
    col = Collector(std)
    return envelope(_calc_ai_work(ai_work, col), col, std)


@mcp.tool(annotations=READ_ONLY)
def size_infra(infra: InfraInput,
               ops_years: Annotated[int, Field(ge=0, le=10, description="운영 연차 수")] = 2,
               standards_year: Annotated[int | None, Field(description="기준 연도(생략 시 최신)")] = None) -> dict[str, Any]:
    """이용자·데이터·토큰 가정으로 서버 대수·저장용량·클라우드 월 비용·연차별 이용료와 API vs 자체GPU 비교를 산정한다.
    단가는 가정값이며 prices로 견적값을 덮어쓴다. 질의 사용자가 있으면 query_daily·active_days를 계획서나 사용자 확인값으로 넣어야 한다
    (기본값 없음 — 추정하지 말 것). 자체GPU면 gpu_operation(상시/기간)을 정한다. 로컬 검산 전용(공개 서버에는 없음)."""
    std = _std(standards_year)
    col = Collector(std)
    return envelope(_size_infra(infra, col, 1 + ops_years), col, std)


@mcp.tool(annotations=WRITES_FILE)
async def build_budget(project: Project,
                       excel: Annotated[bool, Field(description="수식 연동형 엑셀도 함께 만든다(기본 true)")] = True,
                       excel_base64: Annotated[bool, Field(description="엑셀 파일 내용(base64)도 함께 돌려준다 — 다운로드 링크를 "
                                                           "열 수 없는 앱용(엑셀을 직접 재현하지 말 것)")] = False,
                       ctx: Context | None = None) -> dict[str, Any]:
    """프로젝트 전체(개발비·AI작업비·인프라·상용SW·HW·운영)를 연차별 총괄로 묶어 산정액·요구액(천원)을 돌려주고,
    기본으로 엑셀도 만든다 — 원격은 excel.download_url(1시간 유효 링크), 로컬은 excel.path(저장 경로).
    답변 첫머리에 이 엑셀 링크(또는 경로)를 제시하고, 텍스트로는 총괄 요약만 보여준다.
    [필수 규칙] ① 운영망·AI 이용량·구축연도는 추정하지 말 것 — project.sources의 network·ai_usage·build_year가 plan(evidence에
    쪽 번호와 문구)이나 user(질문의 confirm_id + 사용자 답변 요지 answer)가 아니면 금액 대신 status=needs_confirmation과 questions를
    돌려준다. 그 질문을 사용자에게 그대로 묻고 답을 넣어 다시 부른다(묻지 않고 user로 적지 말 것 — 답변 요지는 엑셀에 기록된다). AI 기능이 있는데 이용량이 0이면 사용자 확인 후 infra.ai_usage.confirmed_zero=true.
    ② AI 과업은 draft_from_features 초안에서만(draft_id·catalog_ref 필수). 카탈로그 밖 과업·증액은 overlap_basis 근거가 없으면 거부.
    ③ FP 개발과 함께면 AI 과업에 요구분석·설계 단계 금지. 위반 시 status=rejected와 violations — 사용자에게 묻지 말고 입력을 고친다.
    결과의 fingerprint(입력 지문)가 같으면 금액이 같다. 엑셀을 직접 만들거나 재현하지 말고 서버 파일을 쓴다(링크를 못 쓰면 excel_base64=true).
    needs_confirmation·rejected를 받으면 다른 도구로 금액을 따로 계산해 산정서를 만들지 말 것 — 질문에 답하거나 입력을 고쳐 다시 부른다."""
    std = _std(project.project.standards_year)
    blocked = gate.check(project)
    confirmed = None
    if blocked and not blocked["violations"]:
        project, confirmed = await _elicit_core(project, blocked["questions"], ctx)
        blocked = gate.check(project) if confirmed else blocked
    if blocked:
        return envelope(blocked, None, std)
    col = Collector(std)
    out = envelope(_build_budget(project, col), col, std)
    out["fingerprint"] = out["result"]["fingerprint"]["value"]
    if confirmed:
        out["result"]["confirmed_inputs"] = confirmed
    if not excel:
        return out
    return {"excel": _excel_output(project, ctx, excel_base64), **out}


# ------------------------------------------------------------------ R-10: 핵심 3개만 사용자에게 직접 묻기(elicitation)
def _can_elicit(ctx: Context | None) -> bool:
    """클라이언트가 elicitation을 지원하고, 서버가 요청 중에 되물을 수 있는 연결(stdio)일 때만. 무상태 HTTP는 R-1 질문으로 대체."""
    if ctx is None or _REMOTE:
        return False
    try:
        return ctx.session.check_client_capability(ClientCapabilities(elicitation=ElicitationCapability()))
    except Exception:  # noqa: BLE001 — 요청 컨텍스트가 없으면(직접 호출) 묻지 않는다
        return False


def _elicit_fields(p: Project, keys: set[str]) -> dict:
    u = p.infra.ai_usage if p.infra else None
    f: dict[str, tuple] = {}
    if "build_year" in keys:
        f["build_year"] = (int, Field(p.project.build_year, ge=2000, le=2100, description="구축연도"))
        f["ops_years"] = (int, Field(p.project.ops_years, ge=0, le=10, description="운영 연수"))
    if "network" in keys:
        f["network"] = (str, Field(u.network if u and u.network else "인터넷", description="운영망",
                                   json_schema_extra={"enum": ["인터넷", "폐쇄망"]}))
    if "ai_usage" in keys:
        f["review_cases"] = (float, Field(u.review_cases if u else 0, ge=0, description="연간 AI 문서 검토 건수"))
        f["query_users"] = (float, Field(u.query_users if u else 0, ge=0, description="AI 질의 활성 사용자 수"))
        f["query_daily"] = (float | None, Field(u.query_daily if u else None, ge=0, description="1인당 하루 질의 수"))
        f["active_days"] = (float | None, Field(u.active_days if u else None, gt=0, le=366,
                                                description="연간 AI 이용 일수(시즌제면 실제 운영 일수)"))
        f["gpu_operation"] = (str | None, Field(u.gpu_operation if u else None, description="자체GPU 임차 방식(폐쇄망일 때)",
                                                json_schema_extra={"enum": ["상시", "기간"]}))
        f["gpu_months"] = (int | None, Field(u.gpu_months if u else None, ge=1, le=12, description="기간 임차 개월"))
        f["confirmed_zero"] = (bool, Field(False, description="AI 이용량 0이 맞음(추론비 0원)"))
    return f


async def _elicit_core(p: Project, questions: list[dict], ctx: Context | None) -> tuple[Project, dict | None]:
    """핵심 3개 중 빠진 것만 한 번에 묻는다. 지원하지 않거나 사용자가 거절하면 그대로 돌려준다(R-1 질문 응답으로 대체)."""
    if not questions or not _can_elicit(ctx):
        return p, None
    keys = {q["key"] for q in questions}
    schema = create_model("CoreInputs", **_elicit_fields(p, keys))
    msg = "예산 금액을 크게 바꾸는 값만 확인합니다.\n" + "\n".join(f"- {q['question']}" for q in questions)
    try:
        res = await ctx.elicit(msg, schema)
    except Exception as e:  # noqa: BLE001 — 클라이언트 오류 시 질문 응답으로 대체
        log.warning("elicitation 실패: %s", e)
        return p, None
    if res.action != "accept":
        return p, None
    ans = res.data.model_dump()
    d = p.model_dump()
    if "build_year" in keys:
        d["project"]["build_year"], d["project"]["ops_years"] = ans["build_year"], ans["ops_years"]
    if keys & {"network", "ai_usage"}:
        d["infra"] = d.get("infra") or {}
        u = d["infra"].setdefault("ai_usage", {})
        if "network" in keys:
            u["network"] = ans["network"]
        if "ai_usage" in keys:
            for k in ("review_cases", "query_users", "query_daily", "active_days", "gpu_operation", "gpu_months", "confirmed_zero"):
                u[k] = ans[k]
    answer = ", ".join(f"{k}={v}" for k, v in ans.items() if v is not None)
    for k in keys:
        d.setdefault("sources", {})[k] = {"source": "user", "evidence": "서버 질문(elicitation)에 사용자 응답",
                                          "confirm_id": gate.confirm_id(k, p), "answer": answer[:400]}
    try:
        return Project.model_validate(d), ans
    except ValueError as e:
        log.warning("elicitation 응답이 입력 규칙에 맞지 않음: %s", e)
        return p, None


@mcp.tool(annotations=READ_ONLY)
def review_budget(project: Project,
                  as_of: Annotated[str | None, Field(description="검토 기준일 YYYY-MM-DD(생략 시 오늘)")] = None) -> dict[str, Any]:
    """(금액 요약은 핵심 값 확인·카탈로그 규칙을 통과한 입력에만 붙는다 — 금액은 build_budget에서 받는다.)
    산정서를 규칙 R01~R18(사업기간 과거·구성요소 누락·제경비/기술료/이윤 범위·비공표 직무·이중 계상·감리 혼입·
    보정계수 근거·운영비 누락·가정 단가·별도 과제 중복·FP 유형·AI 분석설계 중복·유지관리 요율·AI/FP 중복·AI 이용량 0·FP 작성 방식)으로 검토한다. 타 기관 산정서도 같은 스키마로 옮겨 넣으면 된다."""
    std = _std(project.project.standards_year)
    col = Collector(std)
    today = date.fromisoformat(as_of) if as_of else None
    result = _review_budget(project, col, today)
    blocked = gate.check(project)
    if blocked and result.get("summary"):
        # 검토 결과(규칙 위반)는 그대로 주되, 확인되지 않은 입력의 연차별 금액은 내보내지 않는다(build_budget 우회 방지)
        result["summary"] = None
        result["amount_note"] = ("핵심 값 확인·카탈로그 규칙을 통과하지 않은 입력이라 금액 요약을 생략했습니다. "
                                 "금액은 build_budget에서 확인 질문에 답한 뒤 받으세요.")
        result["gate"] = {"status": blocked["status"], "questions": [q["key"] for q in blocked["questions"]],
                          "violations": [v["rule"] for v in blocked["violations"]]}
    return envelope(result, col, std)


def _safe_name(name: str) -> str:
    return re.sub(r'[\\/:*?"<>|\s]+', "_", name).strip("_")[:60] or "budget"


def _xlsx_bytes(project: Project) -> tuple[bytes, dict, dict]:
    std = _std(project.project.standards_year)
    computed = _build_budget(project, Collector(std))
    review = _review_budget(project, Collector(std))
    return write_workbook(project, Collector(std), computed, review), computed, review


def _save_local(data: bytes, fname: str, path: str | None, overwrite: bool) -> Path:
    out = Path(path).expanduser() if path else Path.home() / "ai-budget-mcp" / fname
    if out.suffix.lower() != ".xlsx":
        out = out / fname if (out.is_dir() or not out.suffix) else out.with_suffix(".xlsx")
    if out.exists() and not overwrite:
        raise ValueError(f"이미 있는 파일입니다: {out} (overwrite=true로 덮어쓰기)")
    out.parent.mkdir(parents=True, exist_ok=True)
    try:
        out.write_bytes(data)
    except PermissionError:  # 같은 파일이 엑셀에 열려 있으면 시각을 붙여 새 이름으로 저장
        out = out.with_name(f"{out.stem}_{time.strftime('%Y%m%d-%H%M%S')}{out.suffix}")
        out.write_bytes(data)
    return out.resolve()


def _excel_output(project: Project, ctx: Context | None, inline: bool = False) -> dict:
    """build_budget에 붙는 엑셀 정보. 원격은 다운로드 링크, 로컬은 기본 폴더에 저장(같은 이름은 덮어씀).
    inline이면 파일 내용(base64)도 붙인다(R-9: 링크를 못 여는 앱이 엑셀을 임의로 재현하지 않도록)."""
    fname = f"{_safe_name(project.project.name)}_예산산정.xlsx"
    out: dict[str, Any] = {"file_name": fname}
    data = None
    if inline:
        data, _, _ = _xlsx_bytes(project)
        out.update({"mime_type": XLSX_MIME, "bytes": len(data), "base64": base64.b64encode(data).decode(),
                    "base64_note": "서버가 만든 원본 엑셀입니다. base64를 디코딩해 그대로 저장하세요(내용을 다시 만들지 말 것)."})
    if _REMOTE:
        link = _download_link(project, ctx)
        if link:
            out.update({"download_url": link, "note": "엑셀 원본 다운로드 링크(1시간 유효)입니다. 답변 맨 앞에 이 링크를 그대로 보여주세요. 엑셀이나 요약표를 새로 만들어 대신 주지 마세요 — 새로 만든 표는 서버 산정서가 아닙니다(원본에는 0-1_입력조건 시트와 입력 지문이 있습니다)."})
        elif not inline:
            out["note"] = "다운로드 링크를 만들 수 없습니다. excel_base64=true로 다시 부르거나 export_xlsx(inline=true)를 호출하세요."
        return out
    try:
        if data is None:
            data, _, _ = _xlsx_bytes(project)
        path = _save_local(data, fname, None, overwrite=True)
    except (OSError, ValueError) as e:
        out["note"] = f"엑셀 저장 실패: {e}"
        return out
    out.update({"path": str(path), "note": "엑셀 파일을 저장했습니다. 답변 맨 앞에 이 경로를 알려주세요."})
    return out


@mcp.tool(annotations=WRITES_FILE, structured_output=False)
def export_xlsx(project: Project,
                path: Annotated[str | None, Field(description="(로컬) 저장할 .xlsx 경로. 생략 시 ~/ai-budget-mcp/에 저장. 원격에서는 무시")] = None,
                overwrite: Annotated[bool, Field(description="같은 이름 파일 덮어쓰기")] = False,
                inline: Annotated[bool, Field(description="파일 내용을 응답에 첨부(링크를 못 여는 앱용)")] = False,
                ctx: Context | None = None):
    """수식 연동형 예산 산정 엑셀(사용안내·가정단가·총괄·FP목록·개발비·AI작업비·인프라·운영비·민감도·검토결과·엔진검산)만 따로 만든다.
    build_budget이 기본으로 엑셀을 함께 주므로 보통은 필요 없고, 저장 경로를 지정할 때 쓴다.
    로컬은 파일로 저장한다. 원격(ChatGPT·Claude 웹 등)은 1시간 유효한 다운로드 링크(download_url)를 돌려주므로
    사용자에게 그 링크를 그대로 보여준다(엑셀을 새로 만들어 대신 주지 말 것). 서버에는 파일을 남기지 않는다. inline=true면 파일 내용을 응답에 첨부한다.
    build_budget과 같은 필수 규칙(핵심 3개 확인·카탈로그 초안·요구분석/설계 금지)을 적용한다 — 엑셀을 임의로 재현하지 말 것."""
    std = _std(project.project.standards_year)
    blocked = gate.check(project)
    if blocked:
        return [TextContent(type="text", text=json.dumps(envelope(blocked, None, std), ensure_ascii=False))]
    col = Collector(std)
    _build_budget(project, col)  # 경고 수집
    data, computed, review = _xlsx_bytes(project)
    fname = f"{_safe_name(project.project.name)}_예산산정.xlsx"
    s = computed["summary"]
    meta = {"notice": NOTICE, "standards": std.meta(), "warnings": col.unverified() + col.warnings,
            "file_name": fname, "bytes": len(data), "request_total_k": s["request_total"],
            "review_counts": review["counts"], "fingerprint": computed["fingerprint"]["value"]}
    res = EmbeddedResource(type="resource", resource=BlobResourceContents(
        uri=f"file:///{fname}", mimeType=XLSX_MIME, blob=base64.b64encode(data).decode()))
    attach = [res] if inline else []

    if _REMOTE:
        link = _download_link(project, ctx)
        if link:
            meta["download_url"] = link
            meta["download_note"] = "엑셀 원본 다운로드 링크(1시간 유효)입니다. 답변 맨 앞에 이 링크를 그대로 보여주세요. 엑셀이나 요약표를 새로 만들어 대신 주지 마세요 — 새로 만든 표는 서버 산정서가 아닙니다(원본에는 0-1_입력조건 시트와 입력 지문이 있습니다)."
            return [TextContent(type="text", text=json.dumps(meta, ensure_ascii=False)), *attach]
        meta["download_note"] = "다운로드 링크를 만들 수 없어 파일을 응답에 첨부했습니다."
        return [TextContent(type="text", text=json.dumps(meta, ensure_ascii=False)), res]

    meta["path"] = str(_save_local(data, fname, path, overwrite))
    return [TextContent(type="text", text=json.dumps(meta, ensure_ascii=False)), *attach]


# ------------------------------------------------------------------ 원격: 다운로드 링크
def _link_fernet():
    """링크 암호화 키 — AI_BUDGET_LINK_SECRET(없으면 MCP_ACCESS_TOKEN)에서 유도. 둘 다 없으면 링크를 만들지 않는다."""
    secret = os.environ.get("AI_BUDGET_LINK_SECRET", "").strip() or os.environ.get("MCP_ACCESS_TOKEN", "").strip()
    if not secret:
        return None
    from cryptography.fernet import Fernet
    return Fernet(base64.urlsafe_b64encode(hashlib.sha256(b"ai-budget-link:" + secret.encode()).digest()))


def _download_link(project: Project, ctx: Context | None) -> str | None:
    f = _link_fernet()
    request = getattr(getattr(ctx, "request_context", None), "request", None) if ctx else None
    if f is None or request is None:
        return None
    tok = f.encrypt(zlib.compress(project.model_dump_json(exclude_defaults=True).encode(), 9)).decode()
    # 요청 Host로 링크를 만들면 Host 헤더 조작이 링크 도메인에 반영된다 → 원격은 고정 공개 주소만 쓴다
    base = _PUBLIC_BASE_URL or str(request.base_url).rstrip("/")
    store = link_store()
    if store is not None:   # 짧은 링크: 암호화 토큰만 1시간 보관(LLM이 옮겨 적어도 깨지지 않게)
        code = store.put(tok, LINK_TTL)
        if code:
            return f"{base}/d/{code}"
    if len(tok) > LINK_MAX_CHARS:
        return None
    return f"{base}/download?d={tok}"


@mcp.custom_route("/d/{code}", methods=["GET"])
async def download_short(request: Request) -> Response:
    """짧은 링크 — 저장소에서 암호화 토큰을 찾아 /download와 같은 방식으로 엑셀을 만든다."""
    store = link_store()
    tok = store.get(request.path_params.get("code", "")) if store is not None else None
    if not tok:
        return JSONResponse({"error": "링크가 만료되었거나 올바르지 않습니다. 산정을 다시 요청하면 새 링크가 나옵니다."},
                            status_code=410)
    return _workbook_response(tok)


@mcp.custom_route("/download", methods=["GET"])
async def download(request: Request) -> Response:
    """암호화 링크를 풀어 엑셀을 다시 만들어 내려준다(무상태 — 서버에 저장하지 않음)."""
    return _workbook_response(request.query_params.get("d", ""))


def _workbook_response(tok: str) -> Response:
    f = _link_fernet()
    if f is None or not tok or len(tok) > LINK_MAX_CHARS:
        return JSONResponse({"error": "invalid link"}, status_code=400)
    from cryptography.fernet import InvalidToken
    try:
        project = Project.model_validate_json(zlib.decompress(f.decrypt(tok.encode(), ttl=LINK_TTL)))
    except (InvalidToken, zlib.error, ValueError):
        return JSONResponse({"error": "링크가 만료되었거나 올바르지 않습니다. export_xlsx를 다시 호출하세요."}, status_code=410)
    std = _std(project.project.standards_year)
    data = write_workbook(project, Collector(std), _build_budget(project, Collector(std)),
                          _review_budget(project, Collector(std)))
    fname = f"{_safe_name(project.project.name)}_예산산정.xlsx"
    disposition = "attachment; filename=budget.xlsx; filename*=UTF-8" + "''" + quote(fname)
    return Response(data, media_type=XLSX_MIME, headers={"Content-Disposition": disposition, "Cache-Control": "no-store"})


@mcp.custom_route("/health", methods=["GET"])
async def health(request: Request) -> Response:
    return JSONResponse({"ok": True, "version": __version__})


# ------------------------------------------------------------------ HTTP 보호
def _env_int(name: str, default: int) -> int:
    try:
        return int(os.environ.get(name, default))
    except ValueError:
        return default


class PublicLimiter:
    """공개 요청(토큰 없는 호출)의 서버 전체 상한 — 분당(토큰 버킷)과 하루(한국 시각 자정 초기화).
    호출자(IP)별 제한은 두지 않는다: Claude·ChatGPT 커넥터는 각 회사 서버에서 호출해 여러 사용자가 같은 IP를 쓴다.
    서버리스 인스턴스마다 따로 세므로 '인스턴스당' 상한이다. 0이면 해당 상한을 끈다."""

    def __init__(self, per_minute: int, per_day: int):
        self.per_minute, self.per_day = per_minute, per_day
        self.tokens, self.last = float(per_minute), time.monotonic()
        self.day, self.count = self._today(), 0

    @staticmethod
    def _today() -> str:
        return time.strftime("%Y-%m-%d", time.gmtime(time.time() + 9 * 3600))

    def check(self) -> str | None:
        """허용이면 None, 막으면 사유('minute'|'day')."""
        today = self._today()
        if today != self.day:
            self.day, self.count = today, 0
        if self.per_day and self.count >= self.per_day:
            return "day"
        if self.per_minute:
            now = time.monotonic()
            self.tokens = min(self.per_minute, self.tokens + (now - self.last) * self.per_minute / 60)
            self.last = now
            if self.tokens < 1:
                return "minute"
            self.tokens -= 1
        self.count += 1
        return None


def _is_download(path: str) -> bool:
    return path == "/download" or path.startswith("/d/")


class AccessGate:
    """원격 접근 제어.
    - 운영자: MCP_ACCESS_TOKEN을 `Authorization: Bearer <토큰>` 또는 주소 `?token=<토큰>`으로 제시 → 상한 없음.
    - 공개(MCP_PUBLIC_ACCESS=1): 토큰 없이 /mcp 사용. 서버 전체 분당·하루 상한과 작은 본문 상한을 적용.
    - 공개가 아니면 토큰 없는 호출은 401. 틀린 토큰은 어느 모드에서나 401(조용히 공개로 내리지 않음).
    - 원격에서 토큰도 공개 설정도 없으면 /mcp를 503으로 닫는다(fail closed).
    /health는 항상 응답. /download·/d/<코드>는 링크 자체가 권한이며 공개 상한을 함께 센다."""

    def __init__(self, app, token: str, public: bool, closed: bool = False,
                 limiter: PublicLimiter | None = None, public_max_body: int = 0):
        self.app, self.token, self.public, self.closed = app, token, public, closed
        self.limiter, self.public_max_body = limiter, public_max_body

    @staticmethod
    def _presented(scope) -> str:
        for k, v in scope.get("headers", []):
            if k == b"authorization":
                val = v.decode("latin-1")
                if val.lower().startswith("bearer "):
                    return val[7:].strip()
        for part in scope.get("query_string", b"").decode("latin-1").split("&"):
            name, _, value = part.partition("=")
            if name == "token":
                return value
        return ""

    @staticmethod
    def _body_size(scope) -> int:
        for k, v in scope.get("headers", []):
            if k == b"content-length":
                try:
                    return int(v)
                except ValueError:
                    return 0
        return 0

    async def _deny(self, scope, receive, send, status: int, msg: str, headers=None):
        await JSONResponse({"error": msg}, status_code=status, headers=headers)(scope, receive, send)

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or scope["path"] == "/health":
            await self.app(scope, receive, send)
            return
        got = self._presented(scope)
        owner = bool(self.token) and bool(got) and hmac.compare_digest(got.encode(), self.token.encode())
        if got and not owner:
            return await self._deny(scope, receive, send, 401, "unauthorized")
        if not owner and not _is_download(scope["path"]):
            if self.closed:
                return await self._deny(scope, receive, send, 503, "server access is not configured")
            if not self.public:
                return await self._deny(scope, receive, send, 401, "unauthorized")
            if self.public_max_body:
                too_big = f"공개 이용은 요청 크기 {self.public_max_body // 1024}KB까지입니다. 기능 목록을 나눠 보내세요."
                if self._body_size(scope) > self.public_max_body:   # 선언 크기로 먼저 거르고
                    return await self._deny(scope, receive, send, 413, too_big)
                # 헤더가 없거나 청크 전송이어도 실제로 받은 바이트로 다시 센다
                body, more = bytearray(), True
                while more:
                    msg = await receive()
                    if msg["type"] != "http.request":
                        return
                    body.extend(msg.get("body", b""))
                    if len(body) > self.public_max_body:
                        return await self._deny(scope, receive, send, 413, too_big)
                    more = msg.get("more_body", False)
                replayed, upstream = False, receive

                async def receive(_body=bytes(body)):   # noqa: F811 — 읽은 본문을 내부 앱에 다시 넘긴다
                    nonlocal replayed
                    if not replayed:
                        replayed = True
                        return {"type": "http.request", "body": _body, "more_body": False}
                    return await upstream()   # 이후에는 실제 연결 상태(연결 종료 등)를 그대로 전달
        if not owner and self.limiter and scope["method"] in ("POST", "GET") and (scope["path"] == "/mcp" or _is_download(scope["path"])):
            reason = self.limiter.check()
            if reason == "minute":
                log.warning("public rate limited (minute)")
                return await self._deny(scope, receive, send, 429, "요청이 많습니다. 1분 뒤 다시 시도하세요.",
                                        {"Retry-After": "60"})
            if reason == "day":
                log.warning("public rate limited (day)")
                return await self._deny(scope, receive, send, 429, "오늘 공개 이용 한도를 다 썼습니다. 내일 다시 이용하세요.",
                                        {"Retry-After": "3600"})
        await self.app(scope, receive, send)


def _env_list(name: str) -> list[str]:
    return [x.strip() for x in os.getenv(name, "").split(",") if x.strip()]


def _deploy_hosts() -> list[str]:
    """허용 Host — AI_BUDGET_ALLOWED_HOSTS + Vercel이 알려주는 배포 도메인."""
    hosts = _env_list("AI_BUDGET_ALLOWED_HOSTS")
    if ON_VERCEL:
        hosts += [os.environ[k] for k in ("VERCEL_PROJECT_PRODUCTION_URL", "VERCEL_URL", "VERCEL_BRANCH_URL")
                  if os.environ.get(k)]
    return list(dict.fromkeys(h.removeprefix("https://").removeprefix("http://").rstrip("/") for h in hosts))


def http_app(host: str = "0.0.0.0", rate: int | None = None):
    """원격(Streamable HTTP) ASGI 앱. 엔드포인트 /mcp, /health, /download, /d/<코드>(짧은 링크)."""
    global _REMOTE
    _REMOTE = True
    for name in ("build_budget", "export_xlsx"):  # 원격은 파일을 저장하지 않는다
        mcp._tool_manager.get_tool(name).annotations = READ_ONLY
    for name in LOCAL_ONLY_TOOLS:  # 확인 절차 없이 금액을 주는 부분 계산 도구는 공개하지 않는다
        if mcp._tool_manager.get_tool(name) is not None:
            mcp.remove_tool(name)
    mcp.settings.stateless_http = True
    mcp.settings.json_response = True
    mcp.settings.max_request_body_size = 5 * 1024 * 1024
    global _PUBLIC_BASE_URL
    local = host in ("127.0.0.1", "localhost") and not ON_VERCEL
    # Host·Origin 검증(DNS rebinding 방지)은 항상 켠다. 원격에서 허용 도메인을 알 수 없으면 /mcp를 닫는다
    hosts = _deploy_hosts() or (["127.0.0.1", "127.0.0.1:*", "localhost", "localhost:*"] if local else [])
    origins = [f"https://{h}" for h in hosts] + [f"http://{h}" for h in hosts if local] + \
        list(DEFAULT_CLIENT_ORIGINS) + _env_list("AI_BUDGET_ALLOWED_ORIGINS")
    mcp.settings.transport_security = TransportSecuritySettings(
        enable_dns_rebinding_protection=True, allowed_hosts=hosts, allowed_origins=origins)
    base = os.getenv("AI_BUDGET_PUBLIC_BASE_URL", "").strip().rstrip("/")
    if not base and ON_VERCEL and os.environ.get("VERCEL_PROJECT_PRODUCTION_URL"):
        base = "https://" + os.environ["VERCEL_PROJECT_PRODUCTION_URL"]
    _PUBLIC_BASE_URL = base or None
    app = mcp.streamable_http_app()
    if not hosts:
        log.error("허용 호스트를 알 수 없어 /mcp를 막습니다 — AI_BUDGET_ALLOWED_HOSTS를 설정하세요.")
        return AccessGate(app, "", False, closed=True)
    token = os.environ.get("MCP_ACCESS_TOKEN", "").strip()
    public = os.environ.get("MCP_PUBLIC_ACCESS", "").strip().lower() in ("1", "true", "yes")
    per_min = _env_int("AI_BUDGET_PUBLIC_PER_MIN", 120) if rate is None else rate
    limiter = PublicLimiter(per_min, _env_int("AI_BUDGET_PUBLIC_PER_DAY", 3000))
    max_body = _env_int("AI_BUDGET_PUBLIC_MAX_BODY", 1024 * 1024)
    if token or public:
        return AccessGate(app, token, public, limiter=limiter, public_max_body=max_body)
    if not local:
        log.error("MCP_ACCESS_TOKEN과 MCP_PUBLIC_ACCESS가 모두 없어 /mcp를 막습니다.")
        return AccessGate(app, "", False, closed=True, limiter=limiter)
    return app  # 로컬 시험(127.0.0.1): 접근 제어 없음


def main() -> None:
    ap = argparse.ArgumentParser(prog="ai-budget-mcp", description="AI 사업 예산산정 MCP 서버")
    ap.add_argument("--transport", choices=["stdio", "http"], default=os.getenv("AI_BUDGET_TRANSPORT", "stdio"))
    ap.add_argument("--host", default=os.getenv("HOST", "127.0.0.1"))
    ap.add_argument("--port", type=int, default=int(os.getenv("PORT", "8000")))
    ap.add_argument("--rate", type=int, default=None, help="공개 요청 분당 상한(기본 AI_BUDGET_PUBLIC_PER_MIN 또는 120, 0=끔)")
    ap.add_argument("--version", action="version", version=f"ai-budget-mcp {__version__}")
    args = ap.parse_args()

    if args.transport == "stdio":
        mcp.run("stdio")
        return

    import uvicorn

    mcp.settings.host, mcp.settings.port = args.host, args.port
    uvicorn.run(http_app(args.host, args.rate), host=args.host, port=args.port, log_level="warning", access_log=False)


if __name__ == "__main__":
    main()
