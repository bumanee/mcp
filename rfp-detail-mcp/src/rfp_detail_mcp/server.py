"""rfp-detail-mcp — FastMCP 서버(stdio 로컬 · Streamable HTTP 원격).

원칙: 무상태 · LLM 미호출 · 같은 입력 → 같은 초안(draft_id) · 목표값은 '참고값+출처', 담당자 확정 전에는 '확인필요'.
"""
from __future__ import annotations

import argparse
import json
import os
import re
from urllib.parse import quote
from datetime import date
from pathlib import Path
from typing import Annotated, Any, Literal

from mcp.server.fastmcp import Context as McpContext
from mcp.server.fastmcp import FastMCP
from mcp.server.transport_security import TransportSecuritySettings
from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from mcp.types import ToolAnnotations
from pydantic import BaseModel, ConfigDict, Field

from . import __version__
from .engine import data
from .engine.draft import DraftError, draft_requirements as _draft
from .engine.export import build_xlsx
from .engine.review import review as _review
from . import remote

_REMOTE = False             # http 전송이면 True — 파일 시스템에 쓰지 않는다
_PUBLIC_BASE_URL: str | None = None
XLSX_MIME = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
HWPX_MIME = "application/hwp+zip"

INSTRUCTIONS = """공공 AI 사업의 상세 요구사항(상세 RFP) 작성을 돕는 서버입니다. 결과는 담당자 검토용 초안입니다.
역할 분담:
- 당신(LLM)은 사업계획서를 읽고 ①기능 템플릿(list_feature_templates — ai-budget-mcp와 같은 카탈로그)과 업무 대상 이름, ②사업 조건(context)만 고른다.
  요구사항 고유번호·명칭·세부 활동·비기능 표준 문안·목표 참고값은 draft_requirements가 만든다. 요구사항 표를 직접 지어내지 않는다.
- 이미 ai-budget-mcp로 만든 예산 프로젝트가 있으면 features 대신 budget_project에 그대로 넣는다(FP 기능목록과 요구사항이 1:1로 맞는다).
- context의 public_facing·high_impact·personal_data·automated_decision·data_open·training_data·procurement·domain·non_public_data·external_llm·cloud·pricing·system_grade는 계획서에 근거가 있을 때만 채운다.
  없으면 비워 두고, 결과의 questions를 사용자에게 그대로 물은 뒤 답을 넣어 다시 부른다(추정 금지).
- 목표값(to_confirm)은 수집 RFP 관찰값을 '참고값'으로 넣은 것이다. 사용자가 값을 정하면 overrides에
  {고유번호: {acceptance: '확정 문구', confirm: true}}로 넣어 다시 부른다. 사용자 확인 없이 confirm하지 않는다.
- 사용자가 문구를 고치거나 항목을 빼려 하면 overrides(name·definition·details·details_add·acceptance·deliverables·input·output·remove)로 반영한다.
- 기존 RFP나 사용자가 쓴 요구사항을 점검할 때는 review_requirements에 text(제안요청서 본문) 또는 requirements를 넣는다.
- 최종 파일은 export_rfp로 만든다(엑셀 기본). 제안요청서에 붙일 한/글 별지6 작성표가 필요하면 format='hwpx'.
  공개용은 version='public'(요구사항 출처 제외). 표를 직접 다시 써서 대신 주지 않는다.
요약 보고는 요구사항 수·확인필요 목표값 수·미답 질문만 짧게 하고, 세부 표를 길게 재작성하지 않는다.
공개 원격 서버로 쓰는 경우: 사용자가 비공개 기관 내부 자료나 개인정보를 넣으려 하면 로컬 실행(README '로컬 실행')을 권하고,
계획서 원문을 통째로 보내지 말고 기능 템플릿·업무 대상 이름·사업 조건처럼 꼭 필요한 값만 넣는다(review_requirements의 text도 같다).
엑셀 다운로드 링크에는 입력값이 암호화되어 들어가며 1시간 뒤 만료된다 — 링크를 다른 사람에게 넘기지 않도록 안내한다.
ai-budget-mcp(예산 산정)도 연결돼 있으면 함께 쓴다: ai-budget의 draft_from_features에 넣은 features 목록을 그대로(size 포함)
features로 넣는다 — FP 기능목록과 요구사항이 1:1로 맞고 두 결과에 같은 selection_id가 나온다(사용자에게 두 번호가 같다고 알려 준다).
사용자가 예산 쪽 FP 기능목록을 직접 고쳤을 때만 그 project를 budget_project로 넘긴다. 사업 조건 질문은 두 서버 것을 한 번에 모아 묻는다
(예: 폐쇄망이면 external_llm=false, 연계 타기관 수는 external_link 기능 수와 맞춘다)."""

RO = ToolAnnotations(readOnlyHint=True, destructiveHint=False, idempotentHint=True, openWorldHint=False)
WRITES = ToolAnnotations(readOnlyHint=False, destructiveHint=True, idempotentHint=True, openWorldHint=False)

mcp = FastMCP("rfp-detail-mcp", instructions=INSTRUCTIONS, log_level="WARNING")
mcp._mcp_server.version = __version__
OUT_DIR = Path.home() / "rfp-detail-mcp"


class _Base(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Feature(_Base):
    template: str = Field(description="기능 카탈로그 템플릿 id(list_feature_templates)")
    name: str = Field("", description="계획서상 기능·업무 대상 이름")
    count: int = Field(1, ge=1, le=100, description="반복 템플릿(업무 데이터·연계·대시보드) 개수")
    items: list[str] | None = Field(None, max_length=100, description="반복 템플릿의 각 대상 이름(있으면 count 대신)")
    sub: str = ""
    src: str = Field("", description="계획서 근거(쪽·문구) — 요구사항 출처 열에 들어감")
    size: Literal["소", "중", "대"] = Field("중", description="ai-budget-mcp의 AI 과업 규모(예산 전용) — 요구사항에는 쓰지 않는다. "
                                         "ai-budget에 넣은 기능 목록을 그대로 넣을 수 있게 받기만 한다")


class Context(_Base):
    project_type: Literal["신규개발", "고도화", "유지관리", "ISP"] | None = None
    public_facing: bool | None = Field(None, description="국민(외부 이용자)에게 직접 제공")
    high_impact: bool | None = Field(None, description="고영향 AI 영역(기본법 제2조4호) 판단에 쓰임")
    personal_data: bool | None = None
    automated_decision: bool | None = Field(
        None, description="시스템이 사람 개입 없이 개인의 권리·의무에 영향을 주는 결정을 내림(개인정보보호법 제37조의2)")
    data_open: bool | None = Field(None, description="구축 데이터를 국민에게 파일·API로 개방(공공데이터법)")
    non_public_data: bool | None = Field(None, description="비공개(민감·기밀) 업무정보를 AI가 처리")
    external_llm: bool | None = Field(None, description="외부(민간·상용 API) 생성형 모델 사용")
    generative: bool | None = Field(None, description="생략 시 기능 템플릿으로 추론")
    rag: bool | None = Field(None, description="생략 시 rag_chatbot 템플릿 유무로 추론")
    finetune: bool | None = None
    training_data: bool | None = Field(None, description="AI 학습 데이터 구축(가공·라벨링)이 과업에 포함")
    domain: Literal["일반", "보건의료", "교육", "금융", "국방", "재난안전", "기타"] | None = Field(
        None, description="AI 활용 분야 — 보건의료·교육은 분야 법령 요구사항 추가")
    procurement: Literal["개발", "SaaS구매"] | None = Field(None, description="상용 SaaS 구독 구매형이면 'SaaS구매'(개발 전용 요구사항 제외)")
    cloud: Literal["공통기반", "민간클라우드", "자체구축"] | None = None
    pricing: Literal["FP", "MM", "SLA"] | None = None
    system_grade: Literal["A1", "A2", "A3", "A4"] | None = Field(
        None, description="정보시스템 등급(행안부 안정성 고시 제5조) — 가용성·복구 목표를 정함. 계획서·사용자 확인값만")


def _ctx(c: Context | None) -> dict:
    return c.model_dump(exclude_none=True) if c else {}


def _run_draft(features, context, budget_project, overrides):
    try:
        return _draft(features=[f.model_dump(exclude={"size"}) for f in (features or [])], context=_ctx(context),
                      budget_project=budget_project, overrides=overrides)
    except DraftError as e:
        return {"error": str(e)}


@mcp.tool(annotations=RO)
def list_feature_templates() -> dict[str, Any]:
    """기능 카탈로그(ai-budget-mcp v2026.1과 동일). 계획서의 각 기능을 템플릿에 대응시켜 draft_requirements의 features로 넣는다.
    업무 대상 CRUD=work_records, 타 시스템 연계=external_link, AI 요약·검토=doc_review, AI 상담=rag_chatbot, 대시보드=dashboard,
    공통 사용자·권한=common_security, AI 가드레일=ai_governance."""
    cat = data.catalog()
    return {"version": cat["version"], "templates": [
        {"id": t["id"], "name": t["name"], "description": t["description"], "examples": t["examples"],
         "repeat_by": t["count_label"] or None,
         "level4_activities": [f"{x['type']} {x['qty']} — {x['name']}" for x in t["fp_per_count"] + t["fp_once"]]}
        for t in cat["templates"]]}


@mcp.tool(annotations=RO)
def get_rfp_standards(topic: Literal["overview", "categories", "form", "matrix", "must_state", "exclude",
                                     "legal", "ai_items", "review_rules", "procedure", "benchmarks"] = "overview") -> dict[str, Any]:
    """상세 RFP의 법적 근거·분류체계·작성표·사업유형 매칭표·RFP 필수 명시사항·공개 제외 항목·AI 항목·점검 규칙·참고 수치를 조회한다."""
    S = data.standards()
    m = {
        "categories": S["categories"], "form": S["form_fields"], "matrix": S["applicability_by_project_type"],
        "must_state": S["rfp_must_state"], "exclude": S["rfp_exclude_for_security"], "procedure": S["procedure"],
        "review_rules": S["review_rules"], "legal": data.legal(), "ai_items": data.ai_extensions(), "benchmarks": data.benchmarks(),
    }
    if topic == "overview":
        return {"basis": "소프트웨어 진흥법 제44조② → 과기정통부 고시 제2023-15호 제11조(별표2 분석·적용기준, 별지6 세부내용 작성표)",
                "categories": [f"{c['code']} {c['name']}" for c in S["categories"]] + ["CLD 클라우드 서비스 요구사항(확장)"],
                "form_fields": [f["label"] for f in S["form_fields"]["fields"]],
                "topics": sorted(m), "sources": S["_meta"]["sources"]}
    return m[topic]


@mcp.tool(annotations=RO)
def list_requirement_patterns(category: Annotated[str | None, Field(description="SFR·PER·ECR·CLD·INR·DAR·TER·SER·QUR·COR·PMR·PSR")] = None,
                              ai_only: bool = False) -> dict[str, Any]:
    """NIA AI RFP(2025.11~2026.11, 작성표 보유 35건)에서 뽑은 요구사항 패턴. 우수 RFP 6개 계열 중 몇 곳이 쓰는지, 흔한 산출물, 사례 링크.
    원문은 제공하지 않는다(사례는 사업명·고유번호·공고 링크로만)."""
    P = data.load("patterns_summary.json")
    cats = P["categories"]
    if category:
        if category not in cats:
            return {"error": f"분류 코드가 없습니다: {category} (가능: {sorted(cats)})"}
        cats = {category: cats[category]}
    out = {c: [p for p in ps if p["ai_specific"] or not ai_only] for c, ps in cats.items()}
    return {"meta": P["_meta"], "patterns": out}


@mcp.tool(annotations=RO)
def draft_requirements(features: Annotated[list[Feature] | None, Field(max_length=60)] = None,
                       context: Context | None = None,
                       budget_project: Annotated[dict | None, Field(description="ai-budget-mcp 예산 프로젝트(fp.functions 포함). features 대신 사용")] = None,
                       overrides: Annotated[dict[str, dict] | None, Field(description="{고유번호: {confirm, acceptance, details_add, remove, ...}} 담당자 확정·수정")] = None
                       ) -> dict[str, Any]:
    """사업계획서에서 고른 기능 템플릿(또는 ai-budget 예산 프로젝트)과 사업 조건으로 별지6 양식 상세 요구사항 초안을 결정론적으로 만든다.
    반환: requirements(고유번호·명칭·정의·세부내용·입출력·산출정보·관련요구사항·검증기준·출처·상태), summary_table(요구사항 총괄표),
    fp_trace(요구사항-기능점수 추적표), questions(사용자에게 물을 것), to_confirm(확인필요 목표값), coverage, self_review(점검 점수)."""
    r = _run_draft(features, context, budget_project, overrides)
    if "error" in r:
        return r
    rv = _review(r["requirements"], project_type=r["project_type"], generative=r["triggers"]["generative"], ml=r["triggers"].get("ml"), saas=r["triggers"].get("saas", False),
                rag=r["triggers"].get("rag"), public_facing=r["triggers"].get("public_facing"))
    r["self_review"] = {"total": rv["total"], "grade": rv["grade"], "scores": rv["scores"], "findings": rv["findings"][:10]}
    return r


@mcp.tool(annotations=RO)
def review_requirements(text: Annotated[str | None, Field(max_length=600_000, description="제안요청서 본문 텍스트(요구사항 작성표 포함)")] = None,
                        requirements: Annotated[list[dict] | None, Field(max_length=800)] = None,
                        project_type: Literal["신규개발", "고도화", "유지관리", "ISP"] = "신규개발",
                        public_version: bool = False) -> dict[str, Any]:
    """기존 RFP 또는 요구사항 목록의 상세화 수준을 점검한다(100점: 형식20·분류15·상세화25·측정15·법제도15·AI10).
    findings에 규칙별 지적·해당 고유번호·수정 제안이 있다. 점수는 NIA AI RFP 45건 분포(우수 75+ 9건)와 비교할 수 있다."""
    try:
        return _review(requirements=requirements, text=text, project_type=project_type, public_version=public_version)
    except ValueError as e:
        return {"error": str(e)}


@mcp.tool(annotations=WRITES)
def export_rfp(features: Annotated[list[Feature] | None, Field(max_length=60)] = None,
               context: Context | None = None,
               budget_project: dict | None = None,
               overrides: dict[str, dict] | None = None,
               version: Literal["internal", "public"] = "internal",
               title: str = "",
               format: Annotated[Literal["xlsx", "hwpx"], Field(description="xlsx(엑셀, 기본) 또는 hwpx(한/글 — 별지6 작성표)")] = "xlsx",
               path: Annotated[str | None, Field(description="(로컬) 저장 경로(.xlsx 또는 .hwpx). 생략 시 ~/rfp-detail-mcp/. 원격에서는 무시")] = None,
               ctx: McpContext | None = None) -> dict[str, Any]:
    """draft_requirements와 같은 입력(+overrides)으로 초안을 다시 만들어 파일로 준다.
    xlsx 시트: 0_안내·1_요구사항총괄표·2_요구사항목록·3_상세작성표(별지6)·4_FP추적표·5_확인필요.
    hwpx: 고시 [별지 제6호서식] 작성표(요구사항 총괄표 + 요구사항마다 작성표 1개) — 제안요청서에 붙여 쓰는 한/글 문서.
    public은 요구사항 출처를 뺀다. 로컬은 파일로 저장하고 path를, 원격은 1시간 유효한 download_url을 돌려준다
    — 사용자에게 그 링크를 그대로 보여주고 표를 다시 만들지 않는다."""
    r = _run_draft(features, context, budget_project, overrides)
    if "error" in r:
        return r
    meta = {"draft_id": r["draft_id"], "version": version, "format": format, "selection_id": r.get("selection_id"),
            "requirements": len(r["requirements"]),
            "to_confirm": len(r["to_confirm"]), "questions": [q["question"] for q in r["questions"]]}
    if _REMOTE:
        payload = json.dumps({"features": [f.model_dump(exclude_none=True) for f in features or []],
                              "context": _ctx(context), "budget_project": budget_project, "overrides": overrides,
                              "version": version, "title": title, "format": format}, ensure_ascii=False)
        tok = remote.make_token(payload)
        request = getattr(getattr(ctx, "request_context", None), "request", None) if ctx else None
        base = _PUBLIC_BASE_URL or (str(request.base_url).rstrip("/") if request is not None else "")
        if not tok or not base:
            return {**meta, "error": "다운로드 링크를 만들 수 없습니다(입력이 너무 크거나 서버 링크 설정 없음)."}
        kind = "한/글(HWPX)" if format == "hwpx" else "엑셀"
        return {**meta, "download_url": f"{base}/download?d={tok}",
                "note": f"{kind} 원본 다운로드 링크(1시간 유효)입니다. 답변 맨 앞에 그대로 보여주세요. 표를 새로 만들어 대신 주지 마세요."}
    data_bytes = _build_file(r, format, version, title)
    if path:
        out = Path(path).expanduser()
        if out.suffix.lower() != f".{format}":
            return {"error": f"path는 .{format}로 끝나야 합니다"}
    else:
        out = OUT_DIR / f"{_safe(title)}_{r['draft_id']}_{version}_{date.today():%Y%m%d}.{format}"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_bytes(data_bytes)
    return {"path": str(out), **meta}


def _build_file(r: dict, fmt: str, version: str, title: str) -> bytes:
    if fmt == "hwpx":
        from .engine.hwpx_export import build_hwpx   # 한/글 출력 의존성(python-hwpx)은 필요할 때만 불러온다
        return build_hwpx(r, version=version, title=title)
    return build_xlsx(r, version=version, title=title)


def _safe(title: str) -> str:
    return re.sub(r'[\\/:*?"<>|\s]+', "_", title or "상세RFP")[:60]


# ------------------------------------------------------------------ 원격 라우트
@mcp.custom_route("/download", methods=["GET"])
async def download(request: Request) -> Response:
    """암호화 링크를 풀어 파일(엑셀·한/글)을 다시 만들어 내려준다(무상태 — 서버에 저장하지 않음)."""
    raw = remote.read_token(request.query_params.get("d", ""))
    if raw is None:
        return JSONResponse({"error": "링크가 만료되었거나 올바르지 않습니다. export_rfp를 다시 호출하세요."}, status_code=410)
    p = json.loads(raw)
    feats = [Feature(**f) for f in p.get("features") or []] or None
    ctxm = Context(**p["context"]) if p.get("context") else None
    r = _run_draft(feats, ctxm, p.get("budget_project"), p.get("overrides"))
    if "error" in r:
        return JSONResponse(r, status_code=400)
    ver = p.get("version", "internal")
    fmt = "hwpx" if p.get("format") == "hwpx" else "xlsx"
    data_bytes = _build_file(r, fmt, ver, p.get("title", ""))
    fname = f"{_safe(p.get('title', ''))}_{r['draft_id']}_{ver}.{fmt}"
    disposition = f"attachment; filename=rfp.{fmt}; filename*=UTF-8''" + quote(fname)
    return Response(data_bytes, media_type=HWPX_MIME if fmt == "hwpx" else XLSX_MIME,
                    headers={"Content-Disposition": disposition, "Cache-Control": "no-store"})


@mcp.custom_route("/health", methods=["GET"])
async def health(request: Request) -> Response:
    return JSONResponse({"ok": True, "version": __version__})


def http_app(host: str = "0.0.0.0", rate: int | None = None):
    """원격(Streamable HTTP) ASGI 앱. 엔드포인트 /mcp, /health, /download."""
    global _REMOTE, _PUBLIC_BASE_URL
    _REMOTE = True
    mcp._tool_manager.get_tool("export_rfp").annotations = RO   # 원격은 파일을 쓰지 않는다
    mcp.settings.stateless_http = True
    mcp.settings.json_response = True
    local = host in ("127.0.0.1", "localhost") and not remote.ON_VERCEL
    hosts = remote.deploy_hosts() or (["127.0.0.1", "127.0.0.1:*", "localhost", "localhost:*"] if local else [])
    origins = [f"https://{h}" for h in hosts] + [f"http://{h}" for h in hosts if local] + \
        list(remote.DEFAULT_CLIENT_ORIGINS) + remote.env_list("RFP_DETAIL_ALLOWED_ORIGINS")
    mcp.settings.transport_security = TransportSecuritySettings(
        enable_dns_rebinding_protection=True, allowed_hosts=hosts, allowed_origins=origins)
    base = os.getenv("RFP_DETAIL_PUBLIC_BASE_URL", "").strip().rstrip("/")
    if not base and remote.ON_VERCEL and os.environ.get("VERCEL_PROJECT_PRODUCTION_URL"):
        base = "https://" + os.environ["VERCEL_PROJECT_PRODUCTION_URL"]
    _PUBLIC_BASE_URL = base or None
    app = mcp.streamable_http_app()
    if not hosts:
        remote.log.error("허용 호스트를 알 수 없어 /mcp를 막습니다 — RFP_DETAIL_ALLOWED_HOSTS를 설정하세요.")
        return remote.AccessGate(app, "", False, closed=True)
    token = os.environ.get("MCP_ACCESS_TOKEN", "").strip()
    public = os.environ.get("MCP_PUBLIC_ACCESS", "").strip().lower() in ("1", "true", "yes")
    limiter = remote.PublicLimiter(remote.env_int("RFP_DETAIL_PUBLIC_PER_MIN", 120) if rate is None else rate,
                                   remote.env_int("RFP_DETAIL_PUBLIC_PER_DAY", 3000))
    max_body = remote.env_int("RFP_DETAIL_PUBLIC_MAX_BODY", 1024 * 1024)
    if token or public:
        return remote.AccessGate(app, token, public, limiter=limiter, public_max_body=max_body)
    if not local:
        remote.log.error("MCP_ACCESS_TOKEN과 MCP_PUBLIC_ACCESS가 모두 없어 /mcp를 막습니다.")
        return remote.AccessGate(app, "", False, closed=True, limiter=limiter)
    return app   # 로컬 시험(127.0.0.1): 접근 제어 없음


def main():
    ap = argparse.ArgumentParser(prog="rfp-detail-mcp", description="상세 RFP 작성 지원 MCP 서버")
    ap.add_argument("--transport", choices=["stdio", "http"], default=os.getenv("RFP_DETAIL_TRANSPORT", "stdio"))
    ap.add_argument("--host", default=os.getenv("HOST", "127.0.0.1"))
    ap.add_argument("--port", type=int, default=int(os.getenv("PORT", "8000")))
    ap.add_argument("--version", action="version", version=f"rfp-detail-mcp {__version__}")
    args = ap.parse_args()
    if args.transport == "stdio":
        mcp.run()
        return
    import uvicorn
    mcp.settings.host, mcp.settings.port = args.host, args.port
    uvicorn.run(http_app(args.host), host=args.host, port=args.port, log_level="warning", access_log=False)


if __name__ == "__main__":
    main()
