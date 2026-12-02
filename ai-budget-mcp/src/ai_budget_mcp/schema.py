"""프로젝트 입력 스키마(pydantic).

배열 길이·수치 범위에 상한을 둬 원격 공개 시 남용을 막는다.
기관 고유값(이용자 수·데이터 용량 등)은 기본값이 0이며 사용자가 입력한다.
"""
from __future__ import annotations

from typing import Annotated, Literal

from pydantic import AliasChoices, BaseModel, ConfigDict, Field, field_validator, model_validator

MAX_FUNCTIONS = 2000
MAX_TASKS = 500
MAX_MM_TASK = 1000
MAX_ITEMS = 200
MAX_OPS_YEARS = 10

FPType = Literal["ILF", "EIF", "EI", "EO", "EQ"]
AIKind = Literal["기본형", "데이터기반형", "모델기반형"]
AIStage = Literal["요구분석", "설계", "데이터구축", "모델구현·학습", "검증·안정화"]
Money = Field(ge=0, le=1e13)


# 원소·값 단위까지 범위를 거는 숫자 타입(배열 길이 제한만으로는 원소 값이 막히지 않는다)
NonNeg = Annotated[float, Field(ge=0, le=1e12, allow_inf_nan=False)]
Rate = Annotated[float, Field(ge=0, le=2, allow_inf_nan=False)]
Mult = Annotated[float, Field(ge=0, le=1000, allow_inf_nan=False)]
Hours = Annotated[float, Field(ge=0, le=1e6, allow_inf_nan=False)]
LEGACY_BUFFER_MSG = ("여유율(buffer·buffer_policy·buffer_reason·budget.line_buffers)은 0.3.0부터 폐지되었습니다 — "
                     "요구액은 산정액(VAT 포함)입니다. 해당 항목을 빼고 다시 보내세요.")


class _Base(BaseModel):
    # NaN·무한대는 어느 숫자 칸에서도 받지 않는다
    model_config = ConfigDict(extra="forbid", str_max_length=500, allow_inf_nan=False)


class DirectItem(_Base):
    name: str
    amount: float = Money


# ---------------------------------------------------------------- FP
class FPFunction(_Base):
    sub: str = Field("", description="서브시스템(예: A.연계구조맵)")
    name: str = Field(description="기능(데이터·트랜잭션)명")
    type: FPType
    qty: float = Field(1, ge=0, le=10000)
    src: str = Field("", description="계획서 근거(구성요소 번호 등)")
    note: str = ""


class FPLevels(_Base):
    """가이드 표3-24 수준(1~5). 기본값은 계수 1.00인 수준."""
    link: int = Field(3, ge=1, le=5, description="연계복잡성: 1 타기관 연계 없음 · 2 1~2개 · 3 3~5개 · 4 6~10개 · 5 10개 초과")
    perf: int = Field(3, ge=1, le=5, description="성능: 1 요구 없음 · 2 요구 있으나 조치 불필요 · 3 피크타임 중요 · 4 전 업무시간 중요 · 5 설계부터 성능분석")
    env: int = Field(2, ge=1, le=5, description="운영환경호환성: 1 요구 없음 · 2 동일 환경 · 3 유사 환경 · 4 이질 환경 · 5 4+다수 장소 모의훈련")
    sec: int = Field(2, ge=1, le=5, description="보안성: 보안 요구사항 개수(암호화·웹취약점·시큐어코딩·개인정보보호 등) 1~5개 이상")


class FPInput(_Base):
    functions: list[FPFunction] = Field(default_factory=list, max_length=MAX_FUNCTIONS)
    levels: FPLevels | None = Field(None, description="보정계수 수준. 없으면 검토 규칙 R09")
    level_basis: dict[str, str] = Field(default_factory=dict, description="수준별 판단 근거 {link|perf|env|sec: 문구}")
    factor_override: float | None = Field(None, gt=0, le=5, description="(검토용) 근거 없는 단일 보정계수. 계산에는 쓰되 R09 경고")
    profit: float = Field(0.25, ge=0, le=1)
    direct: float = Field(0, ge=0, le=1e12, description="직접경비(원). direct_items가 있으면 그 합계 사용")
    direct_items: list[DirectItem] = Field(default_factory=list, max_length=MAX_ITEMS)
    price_adj: float = Field(0.0, ge=-0.5, le=1, description="FP 단가 추가 보정(인상 예상분)")
    staff: int = Field(5, ge=1, le=500, description="적정 개발인력(기간 참고용)")


# ---------------------------------------------------------------- AI 작업
class AITask(_Base):
    name: str
    kind: AIKind = "기본형"
    stage: AIStage
    job: str = Field(description="KOSA 공표 17개 직무명")
    mm: float = Field(ge=0, le=MAX_MM_TASK)
    note: str = ""
    overlap_basis: str = Field("", description="FP 기능·상용SW와 겹쳐 보이는 과업, 또는 카탈로그 밖 과업을 남기는 근거(계획서 쪽·문구)")
    catalog_ref: str = Field("", description="draft_from_features가 붙인 카탈로그 참조(템플릿/규모/순번). 직접 쓰거나 고치지 말 것 — "
                             "없으면 카탈로그 밖 과업으로 보고 overlap_basis 근거를 요구한다")


class AIWorkInput(_Base):
    tasks: list[AITask] = Field(default_factory=list, max_length=MAX_TASKS)
    overhead: float = Field(1.44, ge=0, le=5, description="제경비율(직접인건비 대비, 가이드 144~154%)")
    techfee: float = Field(0.20, ge=0, le=2, description="기술료율((직접인건비+제경비) 대비)")
    direct: float = Field(0, ge=0, le=1e12)
    direct_items: list[DirectItem] = Field(default_factory=list, max_length=MAX_ITEMS)
    wage_adj: float = Field(0.0, ge=-0.5, le=1, description="공표 임금 대비 보정")
    wage_adj2: float = Field(0.0, ge=-0.5, le=1, description="구축연도까지 추가 보정")


# ---------------------------------------------------------------- 인프라
class DataInput(_Base):
    source_gb: float = Field(0, ge=0, le=1e8, description="원천 데이터 용량(1년차, GB)")
    overhead: float = Field(0.50, ge=0, le=10, description="인덱스·로그 오버헤드")
    growth: float = Field(0.20, ge=0, le=10, description="연 증가율(저장·전송 복리)")
    backup_mult: float = Field(2, ge=0, le=100)
    object_gb: float = Field(0, ge=0, le=1e8)
    egress_gb: float = Field(0, ge=0, le=1e8, description="월 외부 전송량(GB)")


class AIUsageInput(_Base):
    mode: Literal["API", "자체GPU", "auto"] = Field(
        "API", description="auto면 network로 결정: 폐쇄망 → 자체GPU, 인터넷 → API(두 방식 비용은 api_vs_gpu로 함께 제시)")
    network: Literal["인터넷", "폐쇄망"] | None = Field(None, description="운영망. 폐쇄망이면 외부 LLM API를 쓸 수 없음")
    review_cases: float = Field(0, ge=0, le=1e9, description="문서 검토 대상 건수/년")
    review_calls: float = Field(3, ge=0, le=1000)
    review_in: float = Field(30000, ge=0, le=1e7, description="호출당 입력 토큰(검토)")
    review_out: float = Field(3000, ge=0, le=1e7)
    query_users: float = Field(0, ge=0, le=1e8, description="질의 활성 사용자")
    query_daily: float | None = Field(None, ge=0, le=10000, description="1인당 하루 질의 수. 질의 사용자가 있으면 필수(기본값 없음)")
    active_days: float | None = Field(None, gt=0, le=366, validation_alias=AliasChoices("active_days", "workdays"),
                                      description="연간 AI 이용 일수(시즌제면 실제 운영 일수). 질의 사용자가 있거나 자체GPU면 필수(기본값 없음)")
    query_in: float = Field(6000, ge=0, le=1e7)
    query_out: float = Field(800, ge=0, le=1e7)
    peak: float = Field(3, ge=1, le=100)
    prefill_weight: float = Field(0.1, ge=0, le=1)
    gpu_tps: float = Field(1500, gt=0, le=1e7, description="GPU 1장당 출력 처리량(토큰/초)")
    gpu_min: int = Field(2, ge=0, le=1000)
    gpu_hours_month: float = Field(730, ge=0, le=744)
    gpu_operation: Literal["상시", "기간"] | None = Field(
        None, description="자체GPU 가동 방식: 상시(연중 임차) / 기간(시즌에만 임차, gpu_months 필요). 자체GPU면 필수(기본값 없음)")
    gpu_months: int | None = Field(None, ge=1, le=12, description="기간 임차 시 연간 임차 개월")
    confirmed_zero: bool = Field(False, description="AI 기능이 있는데 이용량이 0인 것을 사용자가 확인함(이용료 0원 허용)")
    train_hours: list[Hours] = Field(default_factory=lambda: [0.0], max_length=MAX_OPS_YEARS + 1,
                                     description="연차별 학습·튜닝 GPU 시간 [구축, 운영1, ...]")
    usage_mult: list[Mult] = Field(default_factory=lambda: [0.5, 1.0, 1.5], max_length=MAX_OPS_YEARS + 1,
                                    description="연차별 AI 이용량 배수 [구축, 운영1, ...]")


class Resource(_Base):
    name: str
    spec: str = ""
    qty: Annotated[float, Field(ge=0, le=1e9)] | Literal["was_count", "ha_min", "db_storage_gb_ha", "backup_gb", "object_gb", "egress_gb"]
    unit: str = ""
    price_key: str | None = Field(None, description="prices의 키")
    price: float | None = Field(None, ge=0, le=1e11, description="price_key 대신 직접 단가(원/월)")
    grows: bool = Field(False, description="데이터 증가율 복리 적용(저장·전송)")
    basis: str = ""

    @model_validator(mode="after")
    def _price(self):
        if self.price_key is None and self.price is None:
            raise ValueError(f"자원 '{self.name}': price_key 또는 price 필요")
        return self


class InfraInput(_Base):
    users: dict[str, float] = Field(default_factory=dict, description="이용자 그룹별 인원 {그룹명: 명}")
    concurrency: float = Field(0.10, ge=0, le=1)
    req_per_user: float = Field(0.2, ge=0, le=100, description="동시사용자 1인당 초당 요청")
    tps_per_instance: float = Field(50, gt=0, le=1e6)
    margin: float = Field(0.30, ge=0, le=5, description="시스템 용량 마진(서버·GPU 처리용량 여유, 예산 가산 아님)")
    ha_min: int = Field(2, ge=1, le=100)
    data: DataInput = Field(default_factory=DataInput)
    ai_usage: AIUsageInput = Field(default_factory=AIUsageInput)
    prices: dict[str, NonNeg] = Field(default_factory=dict, max_length=50, description="단가 덮어쓰기. 생략 키는 가정값")
    resources: list[Resource] | None = Field(None, max_length=MAX_ITEMS, description="생략 시 기본 자원 목록")
    build_months: int = Field(8, ge=0, le=12, description="구축연도 클라우드 사용 개월")

    @field_validator("users")
    @classmethod
    def _users(cls, v):
        if len(v) > 50:
            raise ValueError("이용자 그룹은 50개 이하")
        for k, n in v.items():
            if n < 0 or n > 1e8:
                raise ValueError(f"이용자 '{k}' 범위 초과")
        return v


# ---------------------------------------------------------------- 총괄
class PricedItem(_Base):
    name: str
    qty: float = Field(1, ge=0, le=1e6)
    price: float = Money
    note: str = ""
    quoted: bool = Field(False, description="견적 반영 여부(False면 R11 가정값 표시)")


class OpsInput(_Base):
    warranty: int = Field(1, ge=0, le=10, description="SW 무상 하자보수 기간(년, 가이드 1년)")
    maint: float = Field(0.12, ge=0, le=1, description="SW 유지관리 요율(10~15%). maint_tmp가 있으면 무시")
    maint_tmp: float | None = Field(None, ge=0, le=100, description="유지관리 난이도 총점수(TMP, 표4-4). 요율 = 10 + 5×TMP/100 %")
    maint_include_ai_work: bool = Field(False, description="유지관리 요율 대상에 AI 작업비 포함(가이드는 SW개발비만 대상 — 포함 시 경고)")
    cs_warranty: int = Field(1, ge=0, le=10)
    cs_grade: int | None = Field(5, ge=1, le=5, description="상용SW 유지관리 등급(표4-10: 1등급 20%·2 18%·3 16%·4 14%·5 12%)")
    cs_maint: float | None = Field(None, ge=0, le=1, description="상용SW 유지관리 요율 직접 입력(있으면 cs_grade보다 우선)")
    audit: float = Field(0.04, ge=0, le=1, description="감리비 비율(구축비 대비, 가정 — 감리대가는 행안부 고시로 별도 산정)")
    audit_amount: float | None = Field(None, ge=0, le=1e12, description="감리비 직접 금액(원, 감리대가 산정·견적 반영 시). 있으면 audit 비율 대신 사용")


class Period(_Base):
    start: str | None = Field(None, description="YYYY-MM 또는 YYYY.MM")
    end: str | None = None


class ProjectInfo(_Base):
    name: str = "AI 사업"
    build_year: int = Field(ge=2000, le=2100)
    ops_years: int = Field(2, ge=0, le=MAX_OPS_YEARS)
    vat: float = Field(0.10, ge=0, le=1)
    plan_source: str = ""
    period: Period | None = None
    standards_year: int | None = Field(None, description="적용 기준 연도(생략 시 최신)")

    @model_validator(mode="before")
    @classmethod
    def _no_buffer(cls, v):
        # 여유율 폐지: 0(=없음)은 예전 입력 호환으로 무시하고, 0이 아닌 값은 적용된 줄 오해하지 않도록 거부한다
        if isinstance(v, dict):
            v = dict(v)
            for k in ("buffer", "buffer_policy", "buffer_reason"):
                if k in v:
                    val = v.pop(k)
                    if val not in (0, 0.0, None, ""):
                        raise ValueError(LEGACY_BUFFER_MSG)
        return v


class PlanComponent(_Base):
    code: str = Field(description="계획서 구성요소 표기(예: ①)")
    name: str
    keywords: list[str] = Field(default_factory=list, max_length=50)


class SeparateProject(_Base):
    name: str
    keywords: list[str] = Field(max_length=50)


class ReviewInput(_Base):
    plan_components: list[PlanComponent] = Field(default_factory=list, max_length=100)
    separate_projects: list[SeparateProject] = Field(default_factory=list, max_length=100)


SourceKey = Literal["network", "ai_usage", "build_year", "external_agencies", "security_requirements", "users", "data",
                    "audit"]
CORE_KEYS = ("network", "ai_usage", "build_year")


class Provenance(_Base):
    """입력값 출처(R-6). plan이면 계획서 근거(쪽·해당 문구)를 evidence에 적는다."""
    source: Literal["user", "plan", "default"] = Field(description="user 사용자 확인 · plan 계획서 기재 · default 기본값")
    evidence: str = Field("", description="plan이면 필수: 계획서 쪽 번호와 해당 문구(예: '12쪽 추진일정 2027년 구축')")
    confirm_id: str = Field("", max_length=40, description="user면 필수(핵심 3개): build_budget이 질문과 함께 준 확인 번호. 직접 만들 수 없음")
    answer: str = Field("", description="user면 필수(핵심 3개): 사용자가 답한 내용 요지 — 엑셀 입력조건 시트에 기록")

    @model_validator(mode="after")
    def _evidence(self):
        if self.source == "plan" and not self.evidence.strip():
            raise ValueError("source가 plan이면 evidence(계획서 쪽·해당 문구)가 필요합니다")
        return self


class Project(_Base):
    project: ProjectInfo
    fp: FPInput = Field(default_factory=FPInput)
    ai_work: AIWorkInput = Field(default_factory=AIWorkInput)
    infra: InfraInput | None = None
    commercial_sw: list[PricedItem] = Field(default_factory=list, max_length=MAX_ITEMS)
    hardware: list[PricedItem] = Field(default_factory=list, max_length=MAX_ITEMS)
    ops: OpsInput = Field(default_factory=OpsInput)
    review: ReviewInput = Field(default_factory=ReviewInput)
    @model_validator(mode="before")
    @classmethod
    def _no_budget_options(cls, v):
        if isinstance(v, dict) and "budget" in v:
            v = dict(v)
            b = v.pop("budget") or {}
            if any(x not in (0, 0.0, None) for x in (b.get("line_buffers") or {}).values()):
                raise ValueError(LEGACY_BUFFER_MSG)
        return v

    draft_id: str | None = Field(None, description="draft_from_features가 준 초안 ID. AI 과업이 있으면 필수(R-3) — 직접 만들지 말 것")
    selection_id: str | None = Field(None, max_length=64, description="draft_from_features가 준 기능 선택 번호. "
                                     "rfp-detail-mcp에 같은 기능 선택을 넣으면 같은 번호가 나온다(두 결과를 맞춰 보는 용도, 금액 무관)")
    sources: dict[SourceKey, Provenance] = Field(
        default_factory=dict, description="입력값 출처 {network|ai_usage|build_year|...: {source, evidence}}. "
        "핵심 3개(network·ai_usage·build_year)는 plan(쪽 번호 근거) 또는 user(질문의 confirm_id+사용자 답변 요지)여야 산정한다 — "
        "계획서에 없으면 추정하지 말고 사용자에게 물을 것")


# ---------------------------------------------------------------- 초안(draft_from_features)
class DraftFeature(_Base):
    template: str = Field(description="기능 카탈로그 템플릿 id(list_feature_templates)")
    name: str = Field("", description="계획서상 기능명(예: 사업계획서 요약). 비우면 템플릿 이름")
    size: Literal["소", "중", "대"] = Field("중", description="AI 과업 규모(M/M 배수 소 0.6·중 1.0·대 1.6)")
    count: int = Field(1, ge=1, le=100, description="반복 템플릿(업무 데이터·연계·대시보드)의 개수")
    items: list[str] | None = Field(None, max_length=100, description="반복 템플릿의 각 이름(있으면 count 대신 사용)")
    sub: str = Field("", description="서브시스템(업무 영역) 이름. 비우면 기능명")
    src: str = Field("", description="계획서 근거(구성요소 번호 등)")


class DraftContext(_Base):
    project_name: str = "AI 사업"
    build_year: int = Field(ge=2000, le=2100)
    ops_years: int = Field(2, ge=0, le=MAX_OPS_YEARS)
    plan_source: str = ""
    network: Literal["인터넷", "폐쇄망"] | None = Field(None, description="운영망 — LLM API/자체GPU 결정")
    external_agencies: int | None = Field(None, ge=0, le=100, description="연계하는 타 기관 수 → 연계복잡성 수준")
    security_requirements: list[str] | None = Field(None, max_length=20, description="보안 요구사항 목록 → 보안성 수준(개수)")
    perf_level: int | None = Field(None, ge=1, le=5)
    env_level: int | None = Field(None, ge=1, le=5)
    users: dict[str, NonNeg] = Field(default_factory=dict, max_length=50, description="이용자 그룹별 인원")
    data_gb: float = Field(0, ge=0, le=1e8)
    review_cases: float = Field(0, ge=0, le=1e9, description="AI 검토·탐지 대상 건수/년")
    query_users: float = Field(0, ge=0, le=1e8, description="AI 질의응답 활성 사용자 수")
    query_daily: float | None = Field(None, ge=0, le=10000, description="1인당 하루 질의 수(계획서·사용자 확인값만)")
    active_days: float | None = Field(None, gt=0, le=366, description="연간 AI 이용 일수(시즌제면 실제 운영 일수)")
    gpu_operation: Literal["상시", "기간"] | None = Field(None, description="자체GPU 가동 방식(폐쇄망이면 필요)")
    gpu_months: int | None = Field(None, ge=1, le=12, description="기간 임차 개월")
    confirmed_zero: bool = Field(False, description="AI 기능이 있지만 이용량 0을 사용자가 확인함")
    sources: dict[SourceKey, Provenance] = Field(
        default_factory=dict, description="context 값의 출처 {키: {source: user|plan|default, evidence}} — 초안의 project.sources로 옮겨진다")
