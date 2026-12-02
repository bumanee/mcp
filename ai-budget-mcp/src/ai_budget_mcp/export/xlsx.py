"""수정 가능한 예산 산정 엑셀(수식 연동형) 내보내기.

프로젝트 입력(Project)으로 시트·수식을 만든다.
1_가정단가의 노란 칸만 고치면 전체가 다시 계산되며, 엔진 계산값은 10_엔진검산에 고정값으로 함께 남긴다.
"""
from __future__ import annotations

from io import BytesIO

from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter as CL
from openpyxl.worksheet.datavalidation import DataValidation

from ..engine.ai_work import canonical_job
from ..engine.budget import LINES, cs_maint_rate
from ..engine.factors import RANGE_TEXT, unconfirmed_levels
from ..engine.infra import default_resources, gpu_months, per_year, resolve_mode, resolve_prices, usage_days
from ..schema import FPLevels, InfraInput, Project
from ..standards import NOTICE, Collector

FN = "맑은 고딕"
F_IN = Font(name=FN, size=10, color="0000FF")
F_IN_B = Font(name=FN, size=10, color="0000FF", bold=True)
F = Font(name=FN, size=10)
F_B = Font(name=FN, size=10, bold=True)
F_LINK = Font(name=FN, size=10, color="008000")
F_H = Font(name=FN, size=10, bold=True, color="FFFFFF")
F_T = Font(name=FN, size=14, bold=True)
F_S = Font(name=FN, size=11, bold=True, color="1F3864")
F_NOTE = Font(name=FN, size=9, color="595959")
F_WARN = Font(name=FN, size=9, color="C00000")
FILL_IN = PatternFill("solid", fgColor="FFF2CC")
FILL_H = PatternFill("solid", fgColor="1F3864")
FILL_SEC = PatternFill("solid", fgColor="D9E1F2")
FILL_TOT = PatternFill("solid", fgColor="E2EFDA")
FILL_KEY = PatternFill("solid", fgColor="FCE4D6")
_thin = Side(style="thin", color="BFBFBF")
BD = Border(left=_thin, right=_thin, top=_thin, bottom=_thin)
WON = "#,##0;(#,##0);-"
DEC2 = "#,##0.00;(#,##0.00);-"
DEC1 = "#,##0.0;(#,##0.0);-"
PCT = "0.0%;(0.0%);-"
CO = "0.000"

S0, S1, S2, S3 = "0_사용안내", "1_가정단가", "3_FP기능목록", "4_개발비"
S4, S5, S6, S7, S8 = "5_AI작업비", "6_인프라산정", "7_상용SW운영비", "2_총괄", "8_민감도"
S9, S10 = "9_검토결과", "10_엔진검산"
S11 = "0-1_입력조건"
SRC_LABEL = {"user": "사용자 확인", "plan": "계획서", "default": "기본값", None: "출처 미기재"}
SRC_FILL = {"user": PatternFill("solid", fgColor="D9EAD3"), "plan": PatternFill("solid", fgColor="CFE2F3"),
            "default": PatternFill("solid", fgColor="EDEDED"), None: PatternFill("solid", fgColor="F4CCCC")}
SUBS_ORDER_FALLBACK = "기타(목록 외)"


def put(ws, addr, v, font=F, fmt=None, fill=None, align=None, border=True, wrap=False, text=False):
    """셀 쓰기. text=True는 사용자·LLM이 준 문자열 — '='로 시작해도 수식으로 실행되지 않게 문자열 셀로 고정한다."""
    c = ws[addr]
    c.value = v
    if text and isinstance(v, str):
        c.data_type = "s"
    c.font = font
    if fmt:
        c.number_format = fmt
    if fill:
        c.fill = fill
    if border:
        c.border = BD
    c.alignment = Alignment(horizontal=align, vertical="center", wrap_text=wrap) if (align or wrap) \
        else Alignment(vertical="center")
    return c


def header(ws, row, cols, start=1):
    for i, h in enumerate(cols):
        c = ws.cell(row=row, column=start + i, value=h)
        c.font, c.fill, c.border = F_H, FILL_H, BD
        c.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)


def title(ws, text, sub=None):
    ws["A1"] = text
    ws["A1"].data_type = "s"
    ws["A1"].font = F_T
    if sub:
        ws["A2"] = sub
        ws["A2"].data_type = "s"
        ws["A2"].font = F_NOTE
    ws.sheet_view.showGridLines = False


def section(ws, row, text, ncol):
    for c in range(1, ncol + 1):
        ws.cell(row=row, column=c).fill = FILL_SEC
    ws.cell(row=row, column=1, value=text).font = F_S


def widths(ws, cols: str, ws_list):
    for col, w in zip(cols, ws_list):
        ws.column_dimensions[col].width = w


def _size_formula(fp: str, a) -> str:
    """가이드 표3-23 규모 보정계수 엑셀 수식."""
    return (f"IF({fp}<{a('sa_min')},{a('sa_lo')},IF({fp}>{a('sa_max')},{a('sa_hi')},"
            f"{a('sa_a')}*(LN({fp})-{a('sa_b')})^2+{a('sa_c')}))")


class _Inputs:
    """1_가정단가 시트의 입력 칸 배치."""

    def __init__(self, ws):
        self.ws, self.row, self.A = ws, 4, {}

    def sec(self, text):
        self.row += 1
        section(self.ws, self.row, text, 5)
        self.row += 1
        header(self.ws, self.row, ["구분", "항목", "값", "단위", "근거·비고"])
        self.row += 1

    def inp(self, key, label, val, unit, note, fmt=WON, group="", warn=False):
        ws, r = self.ws, self.row
        put(ws, f"A{r}", group)
        put(ws, f"B{r}", label, text=True)
        if isinstance(val, str) and val.startswith("="):
            put(ws, f"C{r}", val, F, fmt)
        else:
            put(ws, f"C{r}", val, F_IN, fmt, FILL_IN)
        put(ws, f"D{r}", unit, align="center")
        put(ws, f"E{r}", note, F_WARN if warn else F_NOTE, wrap=True, text=True)
        self.A[key] = f"C{r}"
        self.row += 1

    def ref(self, key):
        v = self.A[key]
        if ":" in v:
            return f"'{S1}'!{v}"
        col = "".join(c for c in v if c.isalpha())
        row = "".join(c for c in v if c.isdigit())
        return f"'{S1}'!${col}${row}"


def build_workbook(p: Project, col: Collector, computed: dict, review: dict | None = None) -> tuple[Workbook, dict]:
    """워크북과 주요 결과 셀 주소({키: '시트!셀'})를 돌려준다."""
    std = col.std
    info = p.project
    n = 1 + info.ops_years
    years = [info.build_year + i for i in range(n)]
    has_infra = p.infra is not None
    infra = p.infra or InfraInput()
    prices, unreplaced = resolve_prices(infra, col)
    unverified = {k for k, it in std.raw["items"].items() if not it.get("verified")}
    UNV = " ※ 원문 미대조"

    wb = Workbook()
    ws0 = wb.active
    ws0.title = S0
    ws1, ws2, ws3, ws4 = (wb.create_sheet(s) for s in (S1, S2, S3, S4))
    ws5 = wb.create_sheet(S5) if has_infra else None
    ws6, ws7, ws8 = (wb.create_sheet(s) for s in (S6, S7, S8))
    refs: dict[str, str] = {}

    # ============================================================ 1_가정단가
    title(ws1, "1. 가정·단가 (이 시트의 노란 칸만 고치면 전체가 다시 계산됩니다)",
          '파란 글씨+노란 칸 = 입력값 / 검정 = 수식. 금액 단위: 원(VAT 별도). 빨간 비고 = 원문 미대조 또는 가정값(견적 교체 필요)')
    widths(ws1, "ABCDE", [22, 44, 16, 12, 70])
    I = _Inputs(ws1)
    a = I.ref

    I.sec("A. 기본 설정")
    I.inp("y0", "구축 연도", info.build_year, "년", info.plan_source and f"근거 계획서: {info.plan_source}", "0", "기본")
    I.inp("vat", "부가가치세율", info.vat, "%", "", PCT, "기본")

    I.sec("B. 개발비(기능점수 방식, 간이법)")
    it = std.item("fp_unit_price")
    I.inp("fp_price", "기능점수(FP)당 단가", std.fp_unit_price, "원/FP", f"{it['source']['title']}. {it.get('remark', '')}", WON, "개발비")
    I.inp("fp_adj", "FP 단가 추가 보정(인상 예상분)", p.fp.price_adj, "%", "최신 단가 공표 전 인상분(기본 0%)", PCT, "개발비")
    I.inp("profit", "이윤율", p.fp.profit, "%", f"개발원가의 {std.value('profit_max'):.0%} 이내", PCT, "개발비")
    dev_direct_note = "; ".join(f"{d.name} {d.amount:,.0f}원" for d in p.fp.direct_items) or "출장·회의·인쇄 등 실비"
    dev_direct = sum(d.amount for d in p.fp.direct_items) if p.fp.direct_items else p.fp.direct
    I.inp("dev_direct", "직접경비(개발)", dev_direct, "원", dev_direct_note, WON, "개발비")
    levels = p.fp.levels
    lv_labels = {"link": "연계복잡성 수준(1~5)", "perf": "성능 요구수준(1~5)", "env": "운영환경 호환성(1~5)", "sec": "보안성 수준(1~5)"}
    if p.fp.factor_override is None:
        levels = levels or FPLevels()
        for k in ("link", "perf", "env", "sec"):
            I.inp(f"lv_{k}", lv_labels[k], getattr(levels, k), "수준",
                  p.fp.level_basis.get(k) or "판단 근거 기재 필요(R09)", "0", "보정계수", warn=not p.fp.level_basis.get(k))
    else:
        I.inp("fp_override", "보정계수(단일값)", p.fp.factor_override, "계수", "근거 없는 단일값 — 계수별 수준으로 교체 필요(R09)", CO, "보정계수", warn=True)
    I.inp("fp_staff", "적정 개발인력(참고: 기간 산정용)", p.fp.staff, "명", "적정 사업기간 산정용 참고값", "0", "개발비")

    I.sec("C. AI 커스터마이징 작업비(투입인력 방식)")
    I.inp("wage_adj", "임금 보정(공표값 대비)", p.ai_work.wage_adj, "%", "I절 임금표 대비 인상 예상분(기본 0%)", PCT, "AI작업비")
    I.inp("wage_adj2", "추가 임금 보정(구축연도까지)", p.ai_work.wage_adj2, "%", "기본 0%: 예산요구 시점 최신 공표값 적용 원칙", PCT, "AI작업비")
    lo, hi = std.value("overhead_range")
    I.inp("overhead", "제경비율(직접인건비 대비)", p.ai_work.overhead, "%", f"대가산정 가이드: {lo:.0%}~{hi:.0%}", PCT, "AI작업비",
          warn=not lo <= p.ai_work.overhead <= hi)
    lo, hi = std.value("techfee_range")
    I.inp("techfee", "기술료율((직접인건비+제경비) 대비)", p.ai_work.techfee, "%", f"대가산정 가이드: {lo:.0%}~{hi:.0%}", PCT, "AI작업비",
          warn=not lo <= p.ai_work.techfee <= hi)
    ai_direct_note = "; ".join(f"{d.name} {d.amount:,.0f}원" for d in p.ai_work.direct_items) or "평가셋 구축·외부 자문 등"
    ai_direct = sum(d.amount for d in p.ai_work.direct_items) if p.ai_work.direct_items else p.ai_work.direct
    I.inp("ai_direct", "직접경비(AI 작업)", ai_direct, "원", ai_direct_note, WON, "AI작업비")

    user_keys = []
    if has_infra:
        I.sec("D. 이용자·트래픽 (일반 서버 규모산정)")
        for i, (g, cnt) in enumerate(infra.users.items()):
            I.inp(f"u_{i}", f"이용자: {g}", cnt, "명", "", WON, "트래픽")
            user_keys.append(f"u_{i}")
        if not user_keys:
            I.inp("u_0", "이용자", 0, "명", "이용자 수 입력 필요", WON, "트래픽", warn=True)
            user_keys.append("u_0")
        I.inp("conc", "동시사용률", infra.concurrency, "%", "총 사용자 대비 피크 동시사용자 비율", PCT, "트래픽")
        I.inp("req_per", "동시사용자 1인당 초당 요청", infra.req_per_user, "건/초", "사고시간 5초 ≈ 0.2", DEC2, "트래픽")
        I.inp("tps_inst", "WEB/WAS 1대당 처리량", infra.tps_per_instance, "TPS", "성능시험으로 보정", WON, "트래픽")
        I.inp("margin", "시스템 용량 마진", infra.margin, "%", "서버·GPU 처리용량 마진(TTA 정보시스템 하드웨어 규모산정 지침 준용) — 예산 가산 아님", PCT, "트래픽")
        I.inp("ha_min", "최소 이중화 대수", infra.ha_min, "대", "가용성 확보", "0", "트래픽")
        d = infra.data
        I.inp("data_gb", "원천 데이터 용량(1년차)", d.source_gb, "GB", "", WON, "데이터")
        I.inp("data_ovh", "DB 인덱스·로그 오버헤드", d.overhead, "%", "", PCT, "데이터")
        I.inp("data_g", "데이터 연 증가율", d.growth, "%", "", PCT, "데이터")
        I.inp("bk_gen", "백업 보관 배수", d.backup_mult, "배", "", "0", "데이터")
        I.inp("obj_gb", "오브젝트 저장소", d.object_gb, "GB", "문서·로그·분석결과", WON, "데이터")
        I.inp("egress", "월 외부 전송량", d.egress_gb, "GB/월", "", WON, "데이터")

        ai = infra.ai_usage
        I.sec("E. AI 이용량 (운영 1년차 = 배수 1.0 기준)")
        mode, mode_basis = resolve_mode(ai)
        I.inp("llm_mode", "LLM 운영 방식", mode, "선택",
              f"{mode_basis}. API = 토큰 과금 / 자체GPU = GPU 임차 후 자체 모델 운영. 8_민감도에서 손익분기 확인", None, "AI이용")
        I.inp("rv_cases", "문서 검토 대상 건수", ai.review_cases, "건/년", "", WON, "AI이용")
        I.inp("rv_calls", "검토 1건당 LLM 호출 수", ai.review_calls, "회", "", "0", "AI이용")
        I.inp("rv_in", "호출당 입력 토큰(검토)", ai.review_in, "토큰", "한국어는 영어 대비 토큰 2~3배 소모", WON, "AI이용")
        I.inp("rv_out", "호출당 출력 토큰(검토)", ai.review_out, "토큰", "", WON, "AI이용")
        I.inp("q_users", "AI 질의 활성 사용자", ai.query_users, "명", "", WON, "AI이용")
        q_daily, days = usage_days(ai, mode)
        I.inp("q_daily", "1인당 일 질의 수", q_daily, "회/일", "" if ai.query_daily is not None else "미입력(질의 없음)", WON, "AI이용")
        I.inp("workdays", "연간 AI 이용 일수", days, "일", "시즌제면 실제 운영 일수" if ai.active_days is not None
              else "미입력 — 피크 환산용 250일 가정", WON, "AI이용", warn=ai.active_days is None and mode != "API")
        I.inp("q_in", "질의당 입력 토큰", ai.query_in, "토큰", "", WON, "AI이용")
        I.inp("q_out", "질의당 출력 토큰", ai.query_out, "토큰", "", WON, "AI이용")
        I.inp("peak", "피크 배수(평균 대비)", ai.peak, "배", "업무시간 8시간 기준", "0", "AI이용")
        I.inp("prefill_w", "입력 토큰 처리 가중치", ai.prefill_weight, "배", "GPU 처리량 환산 시 입력 토큰은 가볍게", DEC2, "AI이용")
        I.inp("gpu_tps", "GPU 1장당 출력 처리량", ai.gpu_tps, "토큰/초", "벤치마크로 교체", WON, "AI이용")
        I.inp("gpu_min", "자체GPU 최소 장수", ai.gpu_min, "장", "이중화", "0", "AI이용")
        I.inp("gpu_hm", "GPU 월 가동시간", ai.gpu_hours_month, "시간/월", "24×365÷12", WON, "AI이용")
        I.inp("gpu_mon", "GPU 연간 임차 개월", gpu_months(ai), "개월",
              "기간 임차(시즌제)" if ai.gpu_operation == "기간" else "상시 임차 12개월" + ("" if ai.gpu_operation else "(미입력 — 상시 가정)"),
              "0", "AI이용", warn=ai.gpu_operation is None and mode != "API")
        th, mu = per_year(ai.train_hours, n), per_year(ai.usage_mult, n)
        for i, y in enumerate(years):
            lab = "구축연도" if i == 0 else f"운영 {i}년차"
            I.inp(f"tr_h{i}", f"모델 학습·튜닝 GPU 시간({lab})", th[i], "시간", "", WON, "AI이용")
        for i, y in enumerate(years):
            lab = "구축연도" if i == 0 else f"운영 {i}년차"
            I.inp(f"mult{i}", f"이용량 배수({lab})", mu[i], "배", "", DEC2, "AI이용")

        I.sec("F. 클라우드 단가 (월, VAT 별도) — ※ 가정값: 디지털서비스몰·클라우드 사업자 견적으로 반드시 교체")
        for k, meta in std.assumptions["prices"].items():
            is_def = k in unreplaced
            I.inp(f"p_{k}", meta["label"], prices[k], meta["unit"], "가정값(견적 교체 필요)" if is_def else "사용자 입력값",
                  WON, "클라우드", warn=is_def)
        I.inp("cl_m0", "구축연도 클라우드 사용 개월", infra.build_months, "개월", "개발·검증 환경 포함", "0", "클라우드")

    I.sec("G. 운영·유지관리")
    o = p.ops
    I.inp("warranty", "SW 무상 하자보수 기간", o.warranty, "년", "가이드: 사업종료일부터 1년 이내(p.41). 경과 연차부터 유지관리비", "0", "운영")
    lo, hi = std.value("maint_rate_range")
    if o.maint_tmp is not None:
        I.inp("maint_tmp", "유지관리 난이도 총점수(TMP)", o.maint_tmp, "점", "가이드 표4-4(p.185) 0~100점", "0", "운영")
        I.inp("maint", "SW 유지관리 요율", f"=(10+5*{a('maint_tmp')}/100)/100", "%", "요율 = 10 + 5×TMP/100 (%)", PCT, "운영")
    else:
        I.inp("maint", "SW 유지관리 요율", o.maint, "%", f"요율제 {lo:.0%}~{hi:.0%} = 10 + 5×TMP/100 (%) — TMP 산정 권장", PCT, "운영",
              warn=not lo <= o.maint <= hi)
    I.inp("maint_ai", "유지관리 대상에 AI작업비 포함(1/0)", 1 if o.maint_include_ai_work else 0, "선택",
          "가이드 요율제 대상은 SW개발비 재산정가 — 기본 0", "0", "운영", warn=o.maint_include_ai_work)
    I.inp("cs_warranty", "상용SW 무상 유지관리 기간", o.cs_warranty, "년", "", "0", "운영")
    c_rate = cs_maint_rate(o, col)
    cs_note = f"직접 입력" if o.cs_maint is not None else f"{o.cs_grade or 5}등급"
    I.inp("cs_maint", "상용SW 유지관리 요율", c_rate, "%", f"{cs_note} — 가이드 표4-10 등급별 1등급 20%·2등급 18%·3등급 16%·4등급 14%·5등급 12%",
          PCT, "운영")
    I.inp("audit", "감리비 비율(구축비 대비)", o.audit, "%", "가정값 — 감리대가는 SW사업 대가와 별개로 행안부 고시로 산정(가이드 부록 Q3)", PCT, "운영", warn=True)
    if o.audit_amount is not None:
        I.inp("audit_amount", "감리비 직접 금액", o.audit_amount, "원", "감리대가 산정·견적 반영값(비율 대신 적용)", WON, "운영")

    # ---- H. 계수표
    ws = ws1
    row = I.row + 1
    section(ws, row, "H. 계수표 (대가산정 가이드 값 — 원문 대조 후 필요시 수정)", 5)
    row += 1
    header(ws, row, ["FP 유형", "설명", "평균복잡도 가중치", "", "근거"])
    row += 1
    WT0 = row
    desc = {"ILF": "내부논리파일", "EIF": "외부연계파일", "EI": "외부입력", "EO": "외부출력", "EQ": "외부조회"}
    for t, w in std.fp_weights.items():
        put(ws, f"A{row}", t, F_B, align="center")
        put(ws, f"B{row}", desc[t])
        put(ws, f"C{row}", w, F_IN, DEC1, FILL_IN)
        put(ws, f"D{row}", "")
        put(ws, f"E{row}", "간이법 평균복잡도 가중치" + (UNV if "fp_weights" in unverified else ""),
            F_WARN if "fp_weights" in unverified else F_NOTE)
        row += 1
    I.A["wt_type"] = f"$A${WT0}:$A${row - 1}"
    I.A["wt_val"] = f"$C${WT0}:$C${row - 1}"
    row += 1
    header(ws, row, ["보정 항목", "수준", "계수", "", "근거"])
    row += 1
    COEF = {}
    for k, spec in std.adjust_factors.items():
        start = row
        for lv, v in spec["levels"].items():
            put(ws, f"A{row}", spec["label"])
            put(ws, f"B{row}", int(lv), align="center")
            put(ws, f"C{row}", v, F_IN, "0.00", FILL_IN)
            put(ws, f"D{row}", "")
            crit = spec.get("criteria", {}).get(lv, "")
            put(ws, f"E{row}", crit + (UNV if "adjust_factors" in unverified else ""), F_NOTE)
            row += 1
        COEF[k] = (f"$B${start}:$B${row - 1}", f"$C${start}:$C${row - 1}")
    sa = std.value("size_adjust")
    put(ws, f"A{row}", "규모보정 a")
    put(ws, f"B{row}", "계수")
    put(ws, f"C{row}", sa["a"], F_IN, "0.0000", FILL_IN)
    put(ws, f"D{row}", "")
    put(ws, f"E{row}", f"규모보정 = {sa['formula']}" + (UNV if "size_adjust" in unverified else ""), F_NOTE)
    I.A["sa_a"] = f"C{row}"
    row += 1
    for key, lab, val, fmt in (("sa_b", "규모보정 b", sa["b"], "0.0000"), ("sa_c", "규모보정 c(상수)", sa["c"], "0.0000"),
                               ("sa_min", "하한 FP(미만 고정)", sa["min_fp"], "#,##0"), ("sa_lo", "하한 미만 계수", sa["below_min"], "0.0000"),
                               ("sa_max", "상한 FP(초과 고정)", sa["max_fp"], "#,##0"), ("sa_hi", "상한 초과 계수", sa["above_max"], "0.0000")):
        put(ws, f"A{row}", lab)
        put(ws, f"B{row}", "계수")
        put(ws, f"C{row}", val, F_IN, fmt, FILL_IN)
        put(ws, f"D{row}", "")
        put(ws, f"E{row}", "가이드 표3-23(p.149)", F_NOTE)
        I.A[key] = f"C{row}"
        row += 1
    row += 1

    # ---- I. 임금표
    section(ws, row, f"I. SW기술자 평균임금 ({std.year}년 적용 공표값, 월평균·원) → 적용 월임금 자동 계산", 5)
    row += 1
    header(ws, row, ["직무", f"{std.year} 공표 월평균임금", "적용 월임금", "일평균(참고)", "근거"])
    row += 1
    W0 = row
    days = std.value("workdays_per_month")
    wit = std.item("wages")
    for j, w in std.jobs.items():
        put(ws, f"A{row}", j)
        put(ws, f"B{row}", w, F_IN, WON, FILL_IN)
        put(ws, f"C{row}", f"=ROUND(B{row}*(1+{a('wage_adj')})*(1+{a('wage_adj2')}),0)", F, WON)
        put(ws, f"D{row}", f"=ROUND(C{row}/{days},0)", F, WON)
        put(ws, f"E{row}", f"{wit['source']['title']}({wit['source']['published']}), 일평균=월÷{days}일" +
            (UNV if "wages" in unverified else ""), F_WARN if "wages" in unverified else F_NOTE)
        row += 1
    I.A["job"] = f"$A${W0}:$A${row - 1}"
    I.A["jobwage"] = f"$C${W0}:$C${row - 1}"
    ws1.freeze_panes = "A4"

    # ============================================================ 3_FP기능목록
    title(ws2, f"3. FP 기능목록 (간이법){' — ' + info.plan_source if info.plan_source else ''}",
          "행 추가: 빈 행(노란 칸)에 서브시스템·기능명·유형·수량만 입력하면 FP 자동 계산. 유형은 목록에서 선택. 불필요한 기능은 수량 0")
    widths(ws2, "ABCDEFGHI", [6, 20, 44, 8, 8, 9, 9, 30, 24])
    header(ws2, 4, ["No", "서브시스템", "기능(데이터·트랜잭션)", "유형", "수량", "가중치", "FP", "계획서 근거", "비고"])
    FP0, NBLANK = 5, 40
    funcs = p.fp.functions
    dv_t = DataValidation(type="list", formula1='"ILF,EIF,EI,EO,EQ"', allow_blank=True)
    ws2.add_data_validation(dv_t)
    for i in range(len(funcs) + NBLANK):
        r = FP0 + i
        f = funcs[i] if i < len(funcs) else None
        put(ws2, f"A{r}", i + 1, align="center")
        put(ws2, f"B{r}", f.sub if f else None, F_IN, fill=FILL_IN, text=True)
        put(ws2, f"C{r}", f.name if f else None, F_IN, fill=FILL_IN, text=True)
        put(ws2, f"D{r}", f.type if f else None, F_IN, fill=FILL_IN, align="center")
        put(ws2, f"E{r}", f.qty if f else None, F_IN, "0", FILL_IN, align="center")
        put(ws2, f"F{r}", f'=IF(D{r}="","",INDEX({a("wt_val")},MATCH(D{r},{a("wt_type")},0)))', F_LINK, DEC1)
        put(ws2, f"G{r}", f'=IF(D{r}="",0,N(E{r})*F{r})', F, DEC1)
        put(ws2, f"H{r}", f.src if f else None, F_NOTE, wrap=True, text=True)
        put(ws2, f"I{r}", f.note if f else None, F_IN, fill=FILL_IN, text=True)
        dv_t.add(f"D{r}")
    FP1 = FP0 + len(funcs) + NBLANK - 1
    r = FP1 + 1
    put(ws2, f"C{r}", "합계", F_B, fill=FILL_TOT)
    put(ws2, f"D{r}", "", fill=FILL_TOT)
    put(ws2, f"E{r}", f"=SUM(E{FP0}:E{FP1})", F_B, "0", FILL_TOT)
    put(ws2, f"F{r}", "", fill=FILL_TOT)
    put(ws2, f"G{r}", f"=SUM(G{FP0}:G{FP1})", F_B, DEC1, FILL_TOT)
    FPTOT = f"$G${r}"
    widths(ws2, "KLM", [18, 10, 10])
    header(ws2, 4, ["서브시스템별", "FP", "비중"], start=11)
    subs = list(dict.fromkeys(f.sub for f in funcs if f.sub))
    for i, s in enumerate(subs):
        rr = 5 + i
        put(ws2, f"K{rr}", s, F_IN, fill=FILL_IN, text=True)
        put(ws2, f"L{rr}", f"=SUMIF($B${FP0}:$B${FP1},K{rr},$G${FP0}:$G${FP1})", F, DEC1)
        put(ws2, f"M{rr}", f"=IF({FPTOT}=0,0,L{rr}/{FPTOT})", F, PCT)
    rr = 5 + len(subs)
    put(ws2, f"K{rr}", SUBS_ORDER_FALLBACK)
    put(ws2, f"L{rr}", f"={FPTOT}-SUM(L5:L{rr - 1})" if subs else f"={FPTOT}", F, DEC1)
    put(ws2, f"M{rr}", f"=IF({FPTOT}=0,0,L{rr}/{FPTOT})", F, PCT)
    put(ws2, f"K{rr + 1}", "합계", F_B, fill=FILL_TOT)
    put(ws2, f"L{rr + 1}", f"=SUM(L5:L{rr})", F_B, DEC1, FILL_TOT)
    put(ws2, f"M{rr + 1}", f"=SUM(M5:M{rr})", F_B, PCT, FILL_TOT)
    ws2.freeze_panes = "A5"

    # ============================================================ 4_개발비
    title(ws3, "4. SW 개발비 산정 (기능점수 방식)",
          "SW개발비 = 개발원가 + 직접경비 + 이윤 / 개발원가 = FP × FP당 단가 × 보정계수(규모×연계×성능×운영환경×보안)")
    widths(ws3, "ABCDE", [34, 18, 14, 14, 60])
    header(ws3, 4, ["항목", "값", "수준", "단위", "산식·근거"])
    fpref, typeref = f"'{S2}'!$G${FP0}:$G${FP1}", f"'{S2}'!$D${FP0}:$D${FP1}"
    r = 5
    for t in std.fp_weights:
        put(ws3, f"A{r}", f"기능점수 — {t}")
        put(ws3, f"B{r}", f'=SUMIF({typeref},"{t}",{fpref})', F_LINK, DEC1)
        put(ws3, f"C{r}", "")
        put(ws3, f"D{r}", "FP")
        put(ws3, f"E{r}", "3_FP기능목록 유형별 합계", F_NOTE)
        r += 1
    put(ws3, f"A{r}", "총 기능점수", F_B, fill=FILL_KEY)
    put(ws3, f"B{r}", f"=SUM(B5:B{r - 1})", F_B, DEC1, FILL_KEY)
    put(ws3, f"C{r}", "")
    put(ws3, f"D{r}", "FP")
    put(ws3, f"E{r}", "", F_NOTE)
    FPC = f"B{r}"
    refs["total_fp"] = f"{S3}!{FPC}"
    r += 2
    put(ws3, f"A{r}", "규모 보정계수")
    put(ws3, f"B{r}", "=" + _size_formula(FPC, a), F, CO)
    put(ws3, f"C{r}", "")
    put(ws3, f"D{r}", "계수")
    put(ws3, f"E{r}", "a×(ln(FP)−b)²+c, 500FP 미만 1.28·3,000FP 초과 1.153 (가이드 표3-23)", F_NOTE)
    c_size = f"B{r}"
    r += 1
    cref = {}
    if p.fp.factor_override is None:
        for k, spec in std.adjust_factors.items():
            lv, val = COEF[k]
            put(ws3, f"A{r}", f"{spec['label']} 보정계수")
            put(ws3, f"B{r}", f"=INDEX('{S1}'!{val},MATCH({a('lv_' + k)},'{S1}'!{lv},0))", F_LINK, CO)
            put(ws3, f"C{r}", f"={a('lv_' + k)}", F_LINK, "0", align="center")
            put(ws3, f"D{r}", "계수")
            put(ws3, f"E{r}", "수준은 1_가정단가 B절에서 변경", F_NOTE)
            cref[k] = f"B{r}"
            r += 1
        put(ws3, f"A{r}", "보정계수 합(곱)", F_B)
        put(ws3, f"B{r}", f"={c_size}*{'*'.join(cref.values())}", F_B, CO)
        note = ""
    else:
        put(ws3, f"A{r}", "보정계수(단일값 입력)", F_B)
        put(ws3, f"B{r}", f"={a('fp_override')}", F_B, CO)
        note = "근거 없는 단일값(R09) — 규모보정은 참고로만 표시"
    put(ws3, f"C{r}", "")
    put(ws3, f"D{r}", "계수")
    put(ws3, f"E{r}", note, F_WARN)
    c_all = f"B{r}"
    refs["total_factor"] = f"{S3}!{c_all}"
    r += 2
    put(ws3, f"A{r}", "적용 FP당 단가")
    put(ws3, f"B{r}", f"=ROUND({a('fp_price')}*(1+{a('fp_adj')}),0)", F_LINK, WON)
    put(ws3, f"C{r}", "")
    put(ws3, f"D{r}", "원/FP")
    put(ws3, f"E{r}", "", F_NOTE)
    c_up = f"B{r}"
    r += 1
    put(ws3, f"A{r}", "보정 전 개발원가")
    put(ws3, f"B{r}", f"=ROUND({FPC}*{c_up},0)", F, WON)
    put(ws3, f"C{r}", "")
    put(ws3, f"D{r}", "원")
    put(ws3, f"E{r}", "FP × 단가", F_NOTE)
    r += 1
    put(ws3, f"A{r}", "개발원가")
    put(ws3, f"B{r}", f"=ROUND(B{r - 1}*{c_all},0)", F, WON)
    put(ws3, f"C{r}", "")
    put(ws3, f"D{r}", "원")
    put(ws3, f"E{r}", "보정 전 개발원가 × 보정계수", F_NOTE)
    c_cost = f"B{r}"
    r += 1
    put(ws3, f"A{r}", "이윤")
    put(ws3, f"B{r}", f"=ROUND({c_cost}*{a('profit')},0)", F, WON)
    put(ws3, f"C{r}", "")
    put(ws3, f"D{r}", "원")
    put(ws3, f"E{r}", f"개발원가 × 이윤율({std.value('profit_max'):.0%} 이내)", F_NOTE)
    r += 1
    put(ws3, f"A{r}", "직접경비")
    put(ws3, f"B{r}", f"={a('dev_direct')}", F_LINK, WON)
    put(ws3, f"C{r}", "")
    put(ws3, f"D{r}", "원")
    put(ws3, f"E{r}", "", F_NOTE)
    r += 1
    put(ws3, f"A{r}", "SW 개발비 (VAT 별도)", F_B, fill=FILL_KEY)
    put(ws3, f"B{r}", f"=SUM(B{r - 3}:B{r - 1})", F_B, WON, FILL_KEY)
    put(ws3, f"C{r}", "")
    put(ws3, f"D{r}", "원")
    put(ws3, f"E{r}", "→ 2_총괄로 연결", F_NOTE)
    DEVTOT = f"B{r}"
    refs["dev_total"] = f"{S3}!{DEVTOT}"
    r += 2
    section(ws3, r, "참고: 적정 사업기간 (1인 생산성 기준)", 5)
    r += 1
    prod = std.value("productivity")
    expr = str(prod[-1]["fp_per_mm"])
    for row_ in reversed([x for x in prod if x["below"] is not None]):
        expr = f"IF({FPC}<{row_['below']},{row_['fp_per_mm']},{expr})"
    put(ws3, f"A{r}", "1인 생산성")
    put(ws3, f"B{r}", f"={expr}", F, "0")
    put(ws3, f"C{r}", "")
    put(ws3, f"D{r}", "FP/MM")
    put(ws3, f"E{r}", " / ".join(f"{x['below'] or '이상'}:{x['fp_per_mm']}" for x in prod) + UNV, F_NOTE)
    r += 1
    put(ws3, f"A{r}", "1인 총 투입기간")
    put(ws3, f"B{r}", f"={FPC}/B{r - 1}", F, DEC1)
    put(ws3, f"C{r}", "")
    put(ws3, f"D{r}", "MM")
    put(ws3, f"E{r}", "", F_NOTE)
    r += 1
    put(ws3, f"A{r}", "적정 개발기간")
    put(ws3, f"B{r}", f"=B{r - 1}/{a('fp_staff')}", F, DEC1)
    put(ws3, f"C{r}", "")
    put(ws3, f"D{r}", "개월")
    put(ws3, f"E{r}", "1인 총 투입기간 ÷ 투입 인력", F_NOTE)

    # ============================================================ 5_AI작업비
    title(ws4, "5. AI 커스터마이징 작업비 (투입인력 방식)",
          "대가산정 가이드 「커스터마이징 작업비용」(기본형·데이터기반형·모델기반형) 구조 준용. M/M·직무만 고치면 됩니다. 빈 행에 추가 가능")
    widths(ws4, "ABCDEFGH", [36, 13, 14, 18, 8, 14, 16, 40])
    header(ws4, 4, ["AI 기능(과업)", "커스터마이징 유형", "작업 단계", "직무", "M/M", "적용 월임금", "직접인건비", "근거·비고"])
    tasks = p.ai_work.tasks
    AI0, NB = 5, 15
    dv_k = DataValidation(type="list", formula1='"기본형,데이터기반형,모델기반형"', allow_blank=True)
    dv_s = DataValidation(type="list", formula1='"요구분석,설계,데이터구축,모델구현·학습,검증·안정화"', allow_blank=True)
    dv_j = DataValidation(type="list", formula1=f"='{S1}'!{I.A['job']}", allow_blank=True)
    for dv in (dv_k, dv_s, dv_j):
        ws4.add_data_validation(dv)
    for i in range(len(tasks) + NB):
        r = AI0 + i
        t = tasks[i] if i < len(tasks) else None
        job = (canonical_job(t.job, std.jobs, std.job_meta) or t.job) if t else None
        put(ws4, f"A{r}", t.name if t else None, F_IN, fill=FILL_IN, text=True)
        put(ws4, f"B{r}", t.kind if t else None, F_IN, fill=FILL_IN, align="center")
        put(ws4, f"C{r}", t.stage if t else None, F_IN, fill=FILL_IN, align="center")
        put(ws4, f"D{r}", job, F_IN, fill=FILL_IN, text=True)
        put(ws4, f"E{r}", t.mm if t else None, F_IN, DEC1, FILL_IN)
        put(ws4, f"F{r}", f'=IF(D{r}="",0,INDEX({a("jobwage")},MATCH(D{r},{a("job")},0)))', F_LINK, WON)
        put(ws4, f"G{r}", f"=ROUND(N(E{r})*F{r},0)", F, WON)
        put(ws4, f"H{r}", t.note if t else None, F_NOTE, wrap=True, text=True)
        dv_k.add(f"B{r}")
        dv_s.add(f"C{r}")
        dv_j.add(f"D{r}")
    AI1 = AI0 + len(tasks) + NB - 1
    r = AI1 + 1
    put(ws4, f"A{r}", "투입공수 합계 / 직접인건비", F_B, fill=FILL_TOT)
    for c in "BCDF":
        put(ws4, f"{c}{r}", "", fill=FILL_TOT)
    put(ws4, f"E{r}", f"=SUM(E{AI0}:E{AI1})", F_B, DEC1, FILL_TOT)
    put(ws4, f"G{r}", f"=SUM(G{AI0}:G{AI1})", F_B, WON, FILL_TOT)
    put(ws4, f"H{r}", "", fill=FILL_TOT)
    MMTOT = f"E{r}"
    c_lab = f"G{r}"
    refs["ai_labor"] = f"{S4}!{c_lab}"
    r += 2
    put(ws4, f"A{r}", "제경비")
    put(ws4, f"G{r}", f"=ROUND({c_lab}*{a('overhead')},0)", F, WON)
    put(ws4, f"H{r}", "직접인건비 × 제경비율", F_NOTE)
    r += 1
    put(ws4, f"A{r}", "기술료")
    put(ws4, f"G{r}", f"=ROUND(({c_lab}+G{r - 1})*{a('techfee')},0)", F, WON)
    put(ws4, f"H{r}", "(직접인건비+제경비) × 기술료율", F_NOTE)
    r += 1
    put(ws4, f"A{r}", "직접경비")
    put(ws4, f"G{r}", f"={a('ai_direct')}", F_LINK, WON)
    put(ws4, f"H{r}", "", F_NOTE)
    r += 1
    put(ws4, f"A{r}", "AI 커스터마이징 작업비 (VAT 별도)", F_B, fill=FILL_KEY)
    put(ws4, f"G{r}", f"={c_lab}+SUM(G{r - 3}:G{r - 1})", F_B, WON, FILL_KEY)
    put(ws4, f"H{r}", "→ 2_총괄로 연결", F_NOTE)
    AITOT = f"G{r}"
    refs["ai_total"] = f"{S4}!{AITOT}"
    r += 2
    section(ws4, r, "단계별 투입 요약", 8)
    r += 1
    header(ws4, r, ["작업 단계", "M/M", "직접인건비"])
    r += 1
    for st in ("요구분석", "설계", "데이터구축", "모델구현·학습", "검증·안정화"):
        put(ws4, f"A{r}", st)
        put(ws4, f"B{r}", f"=SUMIF($C${AI0}:$C${AI1},A{r},$E${AI0}:$E${AI1})", F, DEC1)
        put(ws4, f"C{r}", f"=SUMIF($C${AI0}:$C${AI1},A{r},$G${AI0}:$G${AI1})", F, WON)
        r += 1
    ws4.freeze_panes = "A5"

    # ============================================================ 6_인프라산정
    if has_infra:
        ws = ws5
        title(ws, "6. 인프라(클라우드) 규모 산정 및 AI 이용량",
              "트래픽 가정(1_가정단가 D·E절) → 서버 수량·저장용량·토큰량·GPU 장수 자동 계산. 고정 수량(노란 칸)은 직접 수정 가능")
        widths(ws, "ABCDEFGH", [30, 20, 12, 12, 14, 16, 10, 46])
        r = 4
        section(ws, r, "가. 트래픽 산정", 8)
        r += 1
        header(ws, r, ["항목", "값", "단위", "", "", "", "", "산식"])
        r += 1

        def line5(label, formula, unit, note, fmt=WON, font=F):
            nonlocal r
            put(ws, f"A{r}", label, F_B if font is F_B else F)
            put(ws, f"B{r}", formula, font, fmt)
            put(ws, f"C{r}", unit)
            put(ws, f"H{r}", note, F_NOTE)
            addr = f"B{r}"
            r += 1
            return addr

        t_users = line5("총 이용자", "=" + "+".join(a(k) for k in user_keys), "명", "이용자 그룹 합계", font=F_LINK)
        t_conc = line5("피크 동시사용자", f"=ROUNDUP({t_users}*{a('conc')},0)", "명", "총 이용자 × 동시사용률")
        t_tps = line5("피크 처리 요구량", f"={t_conc}*{a('req_per')}", "TPS", "동시사용자 × 1인당 초당 요청", DEC1)
        t_was = line5("WEB/WAS 필요 대수", f"=MAX({a('ha_min')},ROUNDUP({t_tps}*(1+{a('margin')})/{a('tps_inst')},0))", "대",
                      "MAX(이중화, 피크TPS×(1+용량 마진)÷1대 처리량)", "0")
        t_db = line5("DB 저장용량(1년차)", f"=ROUNDUP({a('data_gb')}*(1+{a('data_ovh')})*(1+{a('margin')}),0)", "GB",
                     "원천 × (1+오버헤드) × (1+용량 마진)")
        t_bk = line5("백업 용량(1년차)", f"={t_db}*{a('bk_gen')}", "GB", "DB 용량 × 보관 배수")
        r += 1
        section(ws, r, "나. AI 이용량 (운영 1년차 = 배수 1.0)", 8)
        r += 1
        header(ws, r, ["항목", "값", "단위", "", "", "", "", "산식"])
        r += 1
        u_rv = line5("LLM 호출 수(검토)", f"={a('rv_cases')}*{a('rv_calls')}", "회/년", "", font=F_LINK)
        u_q = line5("LLM 호출 수(질의)", f"={a('q_users')}*{a('q_daily')}*{a('workdays')}", "회/년", "", font=F_LINK)
        u_tin = line5("입력 토큰 합계", f"={u_rv}*{a('rv_in')}+{u_q}*{a('q_in')}", "토큰/년", "")
        u_tout = line5("출력 토큰 합계", f"={u_rv}*{a('rv_out')}+{u_q}*{a('q_out')}", "토큰/년", "")
        u_api = line5("API 방식 연 이용료(배수 1.0)",
                      f"=ROUND({u_tin}/1000000*{a('p_token_in')}+{u_tout}/1000000*{a('p_token_out')},0)", "원/년",
                      "입력토큰×입력단가 + 출력토큰×출력단가", font=F_B)
        refs["api_year"] = f"{S5}!{u_api}"
        u_ps = line5("피크 초당 호출", f"=({u_rv}+{u_q})/{a('workdays')}/8/3600*{a('peak')}", "회/초",
                     "연 호출 ÷ 업무일 ÷ 8시간 ÷ 3600 × 피크배수", "0.000")
        u_tk = line5("평균 호출당 환산 토큰", f"=IF(({u_rv}+{u_q})=0,0,({u_tout}+{u_tin}*{a('prefill_w')})/({u_rv}+{u_q}))", "토큰",
                     "(출력 + 입력×가중치) ÷ 호출 수")
        u_gpu = line5("자체GPU 필요 장수(배수 1.0)",
                      f"=MAX({a('gpu_min')},ROUNDUP({u_ps}*{u_tk}*(1+{a('margin')})/{a('gpu_tps')},0))", "장",
                      "MAX(최소, 피크호출×환산토큰×(1+용량 마진)÷GPU 처리량)", "0")
        u_gpuc = line5("자체GPU 방식 연 이용료", f"={u_gpu}*{a('p_gpu_hour')}*{a('gpu_hm')}*{a('gpu_mon')}", "원/년",
                       "GPU 장수 × 시간단가 × 월 가동시간 × 연간 임차 개월", font=F_B)
        u_mode = line5("선택 방식", f"={a('llm_mode')}", "", '1_가정단가 E절 "LLM 운영 방식"', None, F_LINK)
        r += 1
        section(ws, r, "다. 클라우드 자원 목록 (월 비용)", 8)
        r += 1
        header(ws, r, ["자원", "사양", "수량", "단위", "월 단가", "월 비용", "증가형(1)", "수량 근거"])
        r += 1
        IN0 = r
        qref = {"was_count": f"={t_was}", "ha_min": f"={a('ha_min')}", "db_storage_gb_ha": f"={t_db}*{a('ha_min')}",
                "backup_gb": f"={t_bk}", "object_gb": f"={a('obj_gb')}", "egress_gb": f"={a('egress')}"}
        for res in (infra.resources if infra.resources is not None else default_resources(col)):
            put(ws, f"A{r}", res.name, text=True)
            put(ws, f"B{r}", res.spec, text=True)
            if isinstance(res.qty, str):
                put(ws, f"C{r}", qref[res.qty], F_LINK, WON)
            else:
                put(ws, f"C{r}", res.qty, F_IN, WON, FILL_IN)
            put(ws, f"D{r}", res.unit, align="center", text=True)
            if res.price is not None:
                put(ws, f"E{r}", res.price, F_IN, WON, FILL_IN)
            else:
                put(ws, f"E{r}", f"={a('p_' + res.price_key)}", F_LINK, WON)
            put(ws, f"F{r}", f"=ROUND(C{r}*E{r},0)", F, WON)
            put(ws, f"G{r}", 1 if res.grows else 0, F_IN, "0", FILL_IN, align="center")
            put(ws, f"H{r}", res.basis, F_NOTE, text=True)
            r += 1
        for _ in range(4):
            for c in "ABCDEG":
                put(ws, f"{c}{r}", None, F_IN, WON if c in "CE" else None, FILL_IN)
            put(ws, f"F{r}", f"=ROUND(N(C{r})*N(E{r}),0)", F, WON)
            put(ws, f"H{r}", "추가 자원(단가 직접 입력)", F_NOTE)
            r += 1
        IN1 = r - 1
        put(ws, f"A{r}", "월 비용 — 고정형", F_B, fill=FILL_TOT)
        put(ws, f"F{r}", f'=SUMIF(G{IN0}:G{IN1},"<>1",F{IN0}:F{IN1})', F_B, WON, FILL_TOT)
        m_fix = f"F{r}"
        r += 1
        put(ws, f"A{r}", "월 비용 — 증가형(저장·전송)", F_B, fill=FILL_TOT)
        put(ws, f"F{r}", f"=SUMIF(G{IN0}:G{IN1},1,F{IN0}:F{IN1})", F_B, WON, FILL_TOT)
        m_grow = f"F{r}"
        r += 1
        put(ws, f"A{r}", "월 비용 합계(1년차 기준)", F_B, fill=FILL_KEY)
        put(ws, f"F{r}", f"={m_fix}+{m_grow}", F_B, WON, FILL_KEY)
        refs["monthly_total"] = f"{S5}!F{r}"
        put(ws, f"A{r + 2}", "※ 증가형(1)은 데이터 연 증가율을 연차별로 복리 적용. 상세 설계 시 성능시험 결과로 보정", F_NOTE)
        ws.freeze_panes = "A4"

    # ============================================================ 7_상용SW운영비
    ws = ws6
    title(ws, "7. 상용SW·HW 도입 및 연차별 운영비", "수량·단가 입력(견적으로 교체). 연차별 표는 자동 계산")
    YC = [CL(4 + i) for i in range(n)]  # 연차 열 D, E, F, ...
    widths(ws, "ABC" + "".join(YC) + CL(4 + n), [34, 10, 16] + [18] * n + [44])
    NC = CL(4 + n)  # 산식 열
    r = 4

    def priced(label, items, blank_note):
        nonlocal r
        section(ws, r, label, 4 + n)
        r += 1
        header(ws, r, ["품목", "수량", "단가(원)", "금액(원)"] + [""] * (n - 1) + ["비고"])
        r += 1
        s0 = r
        rows_ = list(items) + [None, None]
        for itm in rows_:
            put(ws, f"A{r}", itm.name if itm else None, F_IN, fill=FILL_IN, text=True)
            put(ws, f"B{r}", itm.qty if itm else None, F_IN, "0", FILL_IN, align="center")
            put(ws, f"C{r}", itm.price if itm else None, F_IN, WON, FILL_IN)
            put(ws, f"D{r}", f"=N(B{r})*N(C{r})", F, WON)
            note = (itm.note + (" / 견적 반영" if itm.quoted else " / 가정값·견적 교체")) if itm else blank_note
            put(ws, f"{NC}{r}", note, F_NOTE if (itm is None or itm.quoted) else F_WARN, text=True)
            r += 1
        put(ws, f"A{r}", label.split(" ", 1)[1].split("(")[0].strip() + " 합계", F_B, fill=FILL_KEY)
        put(ws, f"D{r}", f"=SUM(D{s0}:D{r - 1})", F_B, WON, FILL_KEY)
        tot = f"D{r}"
        r += 2
        return tot

    CSTOT = priced("가. 상용SW 도입 (VAT 별도)", p.commercial_sw, "추가 품목 입력")
    HWTOT = priced("나. HW 구매 (VAT 별도)", p.hardware, "추가 품목 입력") if p.hardware else None

    section(ws, r, "다. 연차별 운영비 (VAT 별도, 원)", 4 + n)
    r += 1
    header(ws, r, ["항목", "", ""] + ["구축연도" if i == 0 else f"운영 {i}년차" for i in range(n)] + ["산식"])
    r += 1
    put(ws, f"A{r}", "연도")
    for i, c in enumerate(YC):
        put(ws, f"{c}{r}", f"={a('y0')}+{i}", F_LINK, "0")
    r += 1
    mrow = r
    put(ws, f"A{r}", "클라우드 사용 개월")
    for i, c in enumerate(YC):
        if i == 0:
            put(ws, f"{c}{r}", f"={a('cl_m0')}" if has_infra else 0, F_LINK, "0")
        else:
            put(ws, f"{c}{r}", 12, F_IN, "0", FILL_IN)
    r += 1
    grow_r = r
    put(ws, f"A{r}", "데이터 증가 계수")
    for i, c in enumerate(YC):
        put(ws, f"{c}{r}", 1 if i == 0 else (f"={YC[i - 1]}{r}*(1+{a('data_g')})" if has_infra else 1), F, DEC2)
    put(ws, f"{NC}{r}", "증가형 자원에 복리 적용", F_NOTE)
    r += 1
    mult_r = r
    put(ws, f"A{r}", "AI 이용량 배수")
    for i, c in enumerate(YC):
        put(ws, f"{c}{r}", f"={a(f'mult{i}')}" if has_infra else 0, F_LINK, DEC2)
    r += 1
    tr_r = r
    put(ws, f"A{r}", "학습 GPU 시간")
    for i, c in enumerate(YC):
        put(ws, f"{c}{r}", f"={a(f'tr_h{i}')}" if has_infra else 0, F_LINK, WON)
    r += 1
    yr_r = r
    put(ws, f"A{r}", "운영 경과 연수")
    for i, c in enumerate(YC):
        put(ws, f"{c}{r}", i, F, "0")
    r += 2
    OP = {}

    def op_line(key, label, fn, note):
        nonlocal r
        put(ws, f"A{r}", label, F_B)
        for c in YC:
            put(ws, f"{c}{r}", fn(c), F_LINK, WON)
        put(ws, f"{NC}{r}", note, F_NOTE)
        OP[key] = r
        r += 1

    if has_infra:
        op_line("cloud", "클라우드 인프라 이용료",
                lambda c: f"=ROUND(('{S5}'!{m_fix}+'{S5}'!{m_grow}*{c}{grow_r})*{c}{mrow},0)", "(고정형 + 증가형×증가계수) × 개월")
        op_line("inference", "AI 모델 이용료(추론)",
                lambda c: (f"=ROUND(IF('{S5}'!{u_mode}=\"API\",'{S5}'!{u_api}*{c}{mult_r},"
                           f"MAX({a('gpu_min')},ROUNDUP('{S5}'!{u_ps}*{c}{mult_r}*'{S5}'!{u_tk}*(1+{a('margin')})/{a('gpu_tps')},0))"
                           f"*{a('p_gpu_hour')}*{a('gpu_hm')}*MIN({c}{mrow},{a('gpu_mon')})),0)"),
                "API: 연 이용료×배수 / 자체GPU: 연차 배수로 다시 계산한 GPU 장수 × 시간단가 × 월 가동시간 × MIN(개월, 임차 개월)")
        op_line("training", "AI 모델 학습·튜닝 GPU", lambda c: f"=ROUND({c}{tr_r}*{a('p_gpu_hour')},0)", "학습 GPU 시간 × 시간단가")
    else:
        for k, lab in (("cloud", "클라우드 인프라 이용료"), ("inference", "AI 모델 이용료(추론)"), ("training", "AI 모델 학습·튜닝 GPU")):
            op_line(k, lab, lambda c: 0, "인프라 입력 없음")
    op_line("maint", "SW 유지관리비",
            lambda c: f"=IF({c}{yr_r}>{a('warranty')},ROUND(('{S3}'!{DEVTOT}+'{S4}'!{AITOT}*{a('maint_ai')})*{a('maint')},0),0)",
            "하자보수 기간 경과 후 SW개발비 × 유지관리 요율 (AI작업비는 포함 선택 시만)")
    op_line("cs_maint", "상용SW 유지관리비",
            lambda c: f"=IF({c}{yr_r}>{a('cs_warranty')},ROUND({CSTOT}*{a('cs_maint')},0),0)", "무상기간 경과 후 상용SW 금액 × 요율")

    # ============================================================ 2_총괄
    # 첨부용으로 그대로 쓸 수 있게 비목별 산정액 → 부가세 → 예산 요구액만 둔다(여유율 없음 — 요구액 = 산정액 VAT 포함)
    ws = ws7
    title(ws, f"2. 예산 총괄 — {info.name} (’{str(info.build_year)[2:]} 구축)",
          "비목별 산정액(VAT 별도) → 부가가치세 → 예산 요구액(VAT 포함). 단위: 천원")
    EC = [CL(2 + i) for i in range(n)]            # 연차별 금액 열
    ETOT = CL(2 + n)
    NOTE = CL(3 + n)
    ws.column_dimensions["A"].width = 28
    for c in EC + [ETOT]:
        ws.column_dimensions[c].width = 15
    ws.column_dimensions[NOTE].width = 40
    put(ws, "A4", "산정 단위: 천원", F_NOTE, border=False)
    ylab = ["구축연도" if i == 0 else f"운영{i}년차" for i in range(n)]
    header(ws, 5, ["비목"] + ylab + [f"{n}개년 합계", "산정 근거(시트)"])
    ws.row_dimensions[5].height = 24
    put(ws, "A6", "연도", F_B)
    for i in range(n):
        put(ws, f"{EC[i]}6", f"={a('y0')}+{i}", F_LINK, "0", align="center")
    for c in (ETOT, NOTE):
        put(ws, f"{c}6", "")
    keys = [k for k, _ in LINES if k != "hardware" or HWTOT]
    labels = dict(LINES)
    basis = {"dev": S3, "ai_work": S4, "commercial_sw": S6, "hardware": S6, "audit": f"구축비 × 감리비율({S1})",
             "cloud": S6, "inference": S6, "training": S6, "maint": S6, "cs_maint": S6}
    build_src = {"dev": f"'{S3}'!{DEVTOT}", "ai_work": f"'{S4}'!{AITOT}", "commercial_sw": f"'{S6}'!{CSTOT}"}
    if HWTOT:
        build_src["hardware"] = f"'{S6}'!{HWTOT}"
    r = 7
    L0 = r
    n_build = len(build_src)
    for k in keys:
        put(ws, f"A{r}", labels[k])
        for i, c in enumerate(EC):
            if k in build_src:
                v, fo = (f"=ROUND({build_src[k]}/1000,0)", F_LINK) if i == 0 else (0, F)
            elif k == "audit" and p.ops.audit_amount is not None:   # 감리대가 직접 산정액
                v, fo = (f"=ROUND({a('audit_amount')}/1000,0)", F_LINK) if i == 0 else (0, F)
            elif k == "audit":
                v, fo = (f"=ROUND(SUM({EC[0]}{L0}:{EC[0]}{L0 + n_build - 1})*{a('audit')},0)", F) if i == 0 else (0, F)
            else:
                v, fo = f"=ROUND('{S6}'!{YC[i]}{OP[k]}/1000,0)", F_LINK
            put(ws, f"{c}{r}", v, fo, WON)
        put(ws, f"{ETOT}{r}", f"=SUM({EC[0]}{r}:{EC[-1]}{r})", F, WON)
        put(ws, f"{NOTE}{r}", basis.get(k, ""), F_NOTE, text=True)
        r += 1
    L1 = r - 1
    put(ws, f"A{r}", "소계(VAT 별도)", F_B, fill=FILL_TOT)
    for c in EC + [ETOT]:
        put(ws, f"{c}{r}", f"=SUM({c}{L0}:{c}{L1})", F_B, WON, FILL_TOT)
    put(ws, f"{NOTE}{r}", "", fill=FILL_TOT)
    sub_r = r
    r += 1
    put(ws, f"A{r}", "부가가치세")
    for c in EC:
        put(ws, f"{c}{r}", f"=ROUND({c}{sub_r}*{a('vat')},0)", F, WON)
    # 합계 열은 연차별 부가세의 합(첨부 시 가로 합계가 맞도록 — 합계×세율로 다시 반올림하지 않는다)
    put(ws, f"{ETOT}{r}", f"=SUM({EC[0]}{r}:{EC[-1]}{r})", F, WON)
    put(ws, f"{NOTE}{r}", f"소계 × 부가가치세율({S1})", F_NOTE, text=True)
    vat_r = r
    r += 1
    put(ws, f"A{r}", "예산 요구액(VAT 포함)", F_B, fill=FILL_KEY)
    for c in EC + [ETOT]:
        put(ws, f"{c}{r}", f"={c}{sub_r}+{c}{vat_r}", F_B, WON, FILL_KEY)
    put(ws, f"{NOTE}{r}", "", fill=FILL_KEY)
    est_r = r
    refs["request_total"] = refs["estimate_total"] = f"{S7}!{ETOT}{est_r}"
    for i in range(n):
        refs[f"request_{i}"] = refs[f"estimate_{i}"] = f"{S7}!{EC[i]}{est_r}"
    r += 1
    put(ws, f"A{r}", "예산 요구액(백만원)", F_B, fill=FILL_KEY)
    for c in EC + [ETOT]:
        put(ws, f"{c}{r}", f"=ROUND({c}{est_r}/1000,0)", F_B, WON, FILL_KEY)
    put(ws, f"{NOTE}{r}", "예산요구서 기재용(반올림)", F_NOTE)
    r += 2
    notes = [f"※ {NOTICE}",
             "※ 클라우드·GPU·토큰·상용SW·HW 단가는 가정값 → 제출 전 디지털서비스몰·조달·공급사 견적으로 교체"]
    rng = computed["summary"].get("request_total_range")
    if rng:
        notes.insert(0, f"※ 보정계수 미확정({rng['labels']}): 근거 없이 중립값(1.00)을 임시 적용 — 확정 전 {n}개년 예산 요구액 범위 "
                        f"{rng['min']:,}~{rng['max']:,}천원. {S11} 참조")
    if info.plan_source:
        notes.insert(0, f"※ 작성 기준: {info.plan_source}")
    for t in notes:
        ws[f"A{r}"] = t
        ws[f"A{r}"].data_type = "s"
        ws[f"A{r}"].font = F_NOTE
        r += 1
    ws.freeze_panes = "B7"

    # ============================================================ 8_민감도
    ws = ws8
    title(ws, "8. 민감도 분석", "노란 칸(변동률·배수)을 바꿔 시나리오 비교. 다른 값은 1_가정단가와 연동")
    widths(ws, "ABCDEFG", [20, 14, 14, 18, 18, 18, 30])
    r = 4
    section(ws, r, "가. 기능점수 변동 → SW 개발비 (VAT 별도, 원)", 7)
    r += 1
    header(ws, r, ["FP 변동률", "FP", "규모보정", "개발비", "기준 대비", "", ""])
    r += 1
    other = "*".join(f"'{S3}'!{v}" for v in cref.values()) if cref else "1"
    base_dev = f"'{S3}'!{DEVTOT}"
    for v in (-0.2, -0.1, 0, 0.1, 0.2, 0.4):
        put(ws, f"A{r}", v, F_IN, PCT, FILL_IN, align="center")
        put(ws, f"B{r}", f"='{S3}'!{FPC}*(1+A{r})", F_LINK, DEC1)
        if cref:
            put(ws, f"C{r}", "=" + _size_formula(f"B{r}", a), F, CO)
            fac = f"C{r}*{other}"
        else:
            put(ws, f"C{r}", f"='{S3}'!{c_all}", F_LINK, CO)
            fac = f"C{r}"
        put(ws, f"D{r}", f"=ROUND(B{r}*'{S3}'!{c_up}*{fac}*(1+{a('profit')})+{a('dev_direct')},0)", F, WON)
        put(ws, f"E{r}", f"=IF({base_dev}=0,0,D{r}/{base_dev}-1)", F, PCT)
        r += 1
    r += 1
    if has_infra:
        section(ws, r, "나. AI 이용량 배수 → API vs 자체GPU 연간 비용 (원)", 7)
        r += 1
        header(ws, r, ["이용량 배수", "API 방식", "자체GPU 필요 장수", "자체GPU 방식", "유리한 방식", "", ""])
        r += 1
        for m in (0.5, 1, 2, 5, 10, 20):
            put(ws, f"A{r}", m, F_IN, DEC1, FILL_IN, align="center")
            put(ws, f"B{r}", f"='{S5}'!{u_api}*A{r}", F_LINK, WON)
            put(ws, f"C{r}", f"=MAX({a('gpu_min')},ROUNDUP('{S5}'!{u_ps}*A{r}*'{S5}'!{u_tk}*(1+{a('margin')})/{a('gpu_tps')},0))", F, "0")
            put(ws, f"D{r}", f"=C{r}*{a('p_gpu_hour')}*{a('gpu_hm')}*{a('gpu_mon')}", F, WON)
            put(ws, f"E{r}", f'=IF(B{r}<=D{r},"API","자체GPU")', F, None, align="center")
            r += 1
        put(ws, f"A{r}", "※ 보안등급 판정에 따라 외부 API 사용이 제한되면 비용과 무관하게 공공 AI 공통기반 또는 자체GPU 검토", F_NOTE, border=False)
        r += 2

    # ============================================================ 0_사용안내
    ws = ws0
    title(ws, f"{info.name} — 예산 산정 모델 (예산요구용 추정 초안)",
          f"생성: ai-budget-mcp / 기준 데이터 {std.year} (버전 {std.version})" + (f" / 근거: {info.plan_source}" if info.plan_source else ""))
    ws.column_dimensions["A"].width = 22
    ws.column_dimensions["B"].width = 100
    ws["A3"] = "■ 고지"
    ws["A3"].font = F_S
    ws.merge_cells("B3:B3")
    put(ws, "B3", NOTICE, F_WARN, wrap=True)
    ws.row_dimensions[3].height = 30
    rows = [
        ("■ 색상 규칙", None),
        ("파란 글씨 + 노란 칸", "입력값 — 이 칸만 수정하세요"),
        ("검정 글씨", "수식(자동 계산) — 수정 불필요"),
        ("초록 글씨", "다른 시트에서 끌어온 값"),
        ("주황 칸", "핵심 결과값"),
        ("빨간 비고", "원문 미대조 기준값 또는 가정값(견적 교체 필요)"),
        ("■ 시트 흐름", None),
        (S1, "모든 단가·비율·트래픽·AI 이용량 가정, 계수표·임금표"),
        (S7, "비목별 산정액 → 부가세 → 예산 요구액(천원·백만원). 첨부용 총괄표"),
        (S2, "기능 목록(간이법). 행 추가·수량 조정"),
        (S3, "FP × 단가 × 보정계수 → 개발원가 + 이윤 + 직접경비 = SW 개발비. 적정 개발기간(참고)"),
        (S4, "FP로 측정 안 되는 AI 작업을 M/M × 직무별 임금으로 산정"),
        (S5, "이용자 → 동시사용자 → TPS → 서버 대수, 데이터 용량, LLM 토큰량·GPU 장수, 클라우드 월 비용"),
        (S6, "상용SW·HW 도입비와 연차별 클라우드·AI 이용료·유지관리비"),
        (S8, "FP 변동, AI 이용량(API vs 자체GPU 손익분기) 시나리오"),
        (S11, "입력 조건표 — 핵심 값의 출처(사용자 확인·계획서·기본값)·근거와 입력 지문. LLM 간 결과 비교는 여기서"),
        (S9, "규칙 검토 결과(R01~R18) — 내보내기 시점 고정값"),
        (S10, "엔진 계산값 — 내보내기 시점 고정값(입력을 고치면 수식 시트만 갱신됨)"),
        ("■ 확인 필요 사항", None),
    ]
    for k in sorted(unverified):
        it = std.item(k)
        rows.append((it["label"][:20], f"원문 미대조 — {it.get('remark') or '공표 원문 대조 필요'}"))
    rows.append(("단가", "클라우드·GPU·토큰·상용SW·HW 단가는 가정값 → 견적으로 교체"))
    r = 5
    for k, v in rows:
        if v is None:
            ws[f"A{r}"] = k
            ws[f"A{r}"].font = F_S
            r += 1
            continue
        c = ws[f"A{r}"]
        c.value, c.font, c.border = k, F_B, BD
        if k == "파란 글씨 + 노란 칸":
            c.font, c.fill = F_IN_B, FILL_IN
        if k == "초록 글씨":
            c.font = Font(name=FN, size=10, color="008000", bold=True)
        if k == "주황 칸":
            c.fill = FILL_KEY
        dcell = ws[f"B{r}"]
        dcell.value, dcell.font, dcell.border = v, F, BD
        dcell.alignment = Alignment(wrap_text=True, vertical="center")
        r += 1
    r += 1
    ws[f"A{r}"] = "■ 결과 요약 (천원)"
    ws[f"A{r}"].font = F_S
    r += 1
    for k, fml, fmt in [(f"{n}개년 예산 요구액(VAT 포함)", f"='{S7}'!{ETOT}{est_r}", WON),
                        ("구축연도 예산 요구액", f"='{S7}'!{EC[0]}{est_r}", WON),
                        ("총 기능점수(FP)", f"='{S3}'!{FPC}", DEC1),
                        ("AI 작업 투입공수(M/M)", f"='{S4}'!{MMTOT}", DEC1)]:
        put(ws, f"A{r}", k, F_B)
        put(ws, f"B{r}", fml, F_LINK, fmt, align="left")
        r += 1
    fpr = computed.get("fingerprint")
    if fpr:
        put(ws, f"A{r}", "입력 지문", F_B)
        put(ws, f"B{r}", f"{fpr['value']} (같으면 금액 같음 — {S11} 참조)", F, align="left", text=True)
        r += 1

    _input_sheet(wb.create_sheet(S11), p, computed)

    # ============================================================ 9_검토결과
    if review is not None:
        ws = wb.create_sheet(S9)
        title(ws, "9. 규칙 검토 결과", f"검토일 {review['as_of']} · 오류 {review['counts']['error']} / 경고 {review['counts']['warning']} / 참고 {review['counts']['info']}")
        widths(ws, "ABCDE", [8, 10, 30, 80, 30])
        header(ws, 4, ["규칙", "수준", "항목", "내용", "위치"])
        sev = {"error": "오류", "warning": "경고", "info": "참고"}
        for i, f_ in enumerate(review["findings"]):
            rr = 5 + i
            put(ws, f"A{rr}", f_["rule"], F_B, align="center", fill=FILL_KEY if f_["severity"] == "error" else None)
            put(ws, f"B{rr}", sev[f_["severity"]], align="center")
            put(ws, f"C{rr}", f_["title"], wrap=True, text=True)
            put(ws, f"D{rr}", f_["detail"], wrap=True, text=True)
            put(ws, f"E{rr}", f_["where"], F_NOTE, wrap=True, text=True)

    # ============================================================ 10_엔진검산
    ws = wb.create_sheet(S10)
    title(ws, "10. 엔진 검산값 (내보내기 시점 고정값)", "수식 시트 결과와 같아야 합니다. 입력을 고친 뒤에는 이 시트가 갱신되지 않습니다")
    widths(ws, "AB", [40, 20])
    s = computed["summary"]
    rows10 = [("총 기능점수(FP)", computed["fp"]["total_fp"], DEC1),
              ("보정계수", computed["fp"]["total_factor"], "0.000000"),
              ("SW 개발비(원)", computed["fp"]["total"], WON),
              ("AI 투입공수(M/M)", computed["ai_work"]["total_mm"], DEC1),
              ("AI 직접인건비(원)", computed["ai_work"]["labor"], WON),
              ("AI 작업비(원)", computed["ai_work"]["total"], WON)]
    if computed["infra"]:
        rows10 += [("클라우드 월 비용(원)", computed["infra"]["monthly_total"], WON),
                   ("API 연 이용료(배수 1.0, 원)", computed["infra"]["ai_usage"]["api_cost_year"], WON)]
    for y, e, q in zip(s["years"], s["estimate"], s["request"]):
        rows10 += [(f"{y} 산정액(천원, VAT 포함)", e, WON), (f"{y} 요구액(천원)", q, WON)]
    rows10 += [(f"{n}개년 요구액(천원)", s["request_total"], WON)]
    for i, (k, v, fmt) in enumerate(rows10):
        put(ws, f"A{5 + i}", k)
        put(ws, f"B{5 + i}", v, F, fmt)

    # 시트 순서: 사용안내 → 총괄 → 가정단가 → … (번호순)
    for i, w in enumerate(sorted(wb.worksheets, key=lambda w: float(w.title.split('_')[0].replace('-', '.')))):
        wb.move_sheet(w, offset=i - wb.worksheets.index(w))
    for w in wb.worksheets:
        w.page_setup.orientation = "landscape"
        w.page_setup.fitToWidth = 1
        w.page_setup.fitToHeight = 0
        w.sheet_properties.pageSetUpPr.fitToPage = True

    return wb, refs


def _input_sheet(ws, p: Project, computed: dict) -> None:
    """입력 조건표(R-6·R-8) — 금액을 흔드는 입력의 값·출처·근거와 입력 지문. 내보내기 시점 고정값."""
    fpr = computed.get("fingerprint") or {}
    title(ws, "0-1. 입력 조건표 (출처·근거·입력 지문)",
          f"입력 지문 {fpr.get('value', '-')} · 엔진 {fpr.get('engine', '-')} · 기준 {fpr.get('standards', '-')}"
          + (f" · 초안 {p.draft_id}" if p.draft_id else " · 초안 ID 없음")
          + (f" · 기능 선택 {p.selection_id}" if p.selection_id else ""))
    widths(ws, "ABCDEF", [24, 34, 14, 50, 26, 12])
    header(ws, 4, ["항목", "입력값", "출처", "근거(계획서 쪽·문구 / 확인 내용)", "금액 영향", "핵심"])
    info, infra = p.project, p.infra
    u = infra.ai_usage if infra else None
    fp_basis = p.fp.level_basis
    lv = p.fp.levels
    tasks = p.ai_work.tasks
    off = [t for t in tasks if not t.catalog_ref]
    usage_txt = "-"
    if u:
        mode = (computed.get("infra") or {}).get("ai_usage", {}).get("mode", u.mode)
        usage_txt = (f"검토 {u.review_cases:,.0f}건/년 · 질의 {u.query_users:,.0f}명×"
                     f"{'미입력' if u.query_daily is None else f'{u.query_daily:g}회'}/일×"
                     f"{'미입력' if u.active_days is None else f'{u.active_days:g}일'} · {mode}"
                     + (f"({u.gpu_operation or '상시 가정'}{f' {u.gpu_months}개월' if u.gpu_operation == '기간' else ''})"
                        if mode != "API" else "") + (" · 0 확인" if u.confirmed_zero else ""))
    rows = [
        ("운영망", u.network if u and u.network else "미입력", "network", "큼 — API↔자체GPU 연 수억 원", True),
        ("AI 이용량", usage_txt, "ai_usage", "큼 — 추론비 3년 0~수십억 원", True),
        ("구축연도·운영연수", f"{info.build_year}년 구축 · {info.ops_years}년 운영", "build_year", "중간 — 단가 연도·연차 배분", True),
        ("이용자 수", ", ".join(f"{k} {v:,.0f}" for k, v in infra.users.items()) if infra and infra.users else "미입력",
         "users", "작음 — 서버 대수", False),
        ("원천 데이터 용량", f"{infra.data.source_gb:,.0f}GB · 오브젝트 {infra.data.object_gb:,.0f}GB" if infra else "-",
         "data", "작음 — 스토리지", False),
        ("감리비", f"{p.ops.audit_amount:,.0f}원(직접)" if p.ops.audit_amount is not None else f"구축비의 {p.ops.audit:.0%}",
         "audit", "작음", False),
    ]
    r = 5
    for label, val, key, impact, core in rows:
        src = p.sources.get(key)
        sk = src.source if src else None
        put(ws, f"A{r}", label, F_B, text=True)
        put(ws, f"B{r}", val, wrap=True, text=True)
        put(ws, f"C{r}", SRC_LABEL[sk], F_B, fill=SRC_FILL[sk], align="center", text=True)
        why = ""
        if src:
            why = " / ".join(x for x in (f"답변: {src.answer}" if src.answer else "", src.evidence,
                                         f"확인 번호 {src.confirm_id}" if src.confirm_id else "") if x)
        put(ws, f"D{r}", why, wrap=True, text=True)
        put(ws, f"E{r}", impact, F_NOTE, wrap=True, text=True)
        put(ws, f"F{r}", "필수 확인" if core else "", F_B, align="center", text=True)
        r += 1
    # 보정계수 4개 — 근거 없이 적용된 계수는 '미확정'으로 표시하고 실제 계수 범위를 보여준다
    unc = set(unconfirmed_levels(p.fp))
    fsrc = {"link": "external_agencies", "sec": "security_requirements"}
    for k, label in (("link", "연계복잡성(타기관 연계)"), ("perf", "성능 요구수준"), ("env", "운영환경 호환성"), ("sec", "보안성(보안 요구사항)")):
        level = getattr(lv, k) if lv else "-"
        basis = fp_basis.get(k, "")
        src = p.sources.get(fsrc.get(k, ""))
        if k in unc:
            val, status, fill = f"미확정 — 중립값 수준{level}(1.00) 임시 적용", "미확정", SRC_FILL[None]
        elif "가정 승인" in basis:
            val, status, fill = f"수준 {level}", "가정 승인", SRC_FILL["user"]
        else:
            sk = src.source if src else "plan"
            val, status, fill = f"수준 {level}", SRC_LABEL[sk] if src else "근거 기재", SRC_FILL[sk]
        put(ws, f"A{r}", label, F_B, text=True)
        put(ws, f"B{r}", val, wrap=True, text=True)
        put(ws, f"C{r}", status, F_B, fill=fill, align="center", text=True)
        put(ws, f"D{r}", (src.evidence + " / " if src and src.evidence else "") + basis, wrap=True, text=True)
        put(ws, f"E{r}", f"중간 — 개발비 계수 {RANGE_TEXT[k]}", F_NOTE, wrap=True, text=True)
        put(ws, f"F{r}", "확인 필요" if k in unc else "", F_B, align="center", text=True)
        r += 1
    rng = computed.get("summary", {}).get("request_total_range")
    if rng:
        put(ws, f"A{r}", "보정계수 미확정 시 범위", F_B, text=True)
        put(ws, f"B{r}", f"예산 요구액 {rng['min']:,}~{rng['max']:,}천원", F_B, wrap=True, text=True)
        put(ws, f"C{r}", "미확정", F_B, fill=SRC_FILL[None], align="center", text=True)
        put(ws, f"D{r}", f"{rng['labels']}을(를) 가이드 표3-24 수준 1~5로 바꿔 다시 계산한 범위. 근거를 확정하면 사라집니다.",
            wrap=True, text=True)
        put(ws, f"E{r}", "네 계수 합계 최대 −27%~+57%", F_NOTE, wrap=True, text=True)
        put(ws, f"F{r}", "확인 필요", F_B, align="center", text=True)
        r += 1
    ai_src = "user" if not off else None
    put(ws, f"A{r}", "AI 과업", F_B, text=True)
    put(ws, f"B{r}", f"{len(tasks)}건 {sum(t.mm for t in tasks):g} M/M — 카탈로그 {len(tasks) - len(off)}건 / "
                     f"카탈로그 밖 {len(off)}건 {sum(t.mm for t in off):g} M/M", wrap=True, text=True)
    put(ws, f"C{r}", "카탈로그" if not off else "카탈로그 밖 포함", F_B, fill=SRC_FILL[ai_src], align="center", text=True)
    put(ws, f"D{r}", " / ".join(f"{t.name}: {t.overlap_basis}" for t in off) or "draft_from_features 초안", wrap=True, text=True)
    put(ws, f"E{r}", "큼 — 서버가 카탈로그 사용 강제(R-3)", F_NOTE, wrap=True, text=True)
    put(ws, f"F{r}", "서버 강제", F_B, align="center", text=True)
    r += 2
    put(ws, f"A{r}", "출처 색", F_B, border=False)
    for i, sk in enumerate(("user", "plan", "default", None)):
        put(ws, f"{'BCDE'[i]}{r}", SRC_LABEL[sk], fill=SRC_FILL[sk], align="center", text=True)
    r += 2
    section(ws, r, "입력 지문 — 영역별 해시(다른 산정서와 비교해 다른 영역을 찾는다)", 6)
    r += 1
    header(ws, r, ["영역", "해시", "", "", "", ""])
    r += 1
    for k, h in (fpr.get("sections") or {}).items():
        put(ws, f"A{r}", k, F_B, text=True)
        put(ws, f"B{r}", h, text=True)
        r += 1
    put(ws, f"A{r + 1}", "※ 지문은 금액에 영향을 주는 입력만 해시합니다(기능 이름·근거 문구·순서 제외). 같은 지문이면 같은 금액입니다.",
        F_NOTE, border=False)


def write_workbook(p: Project, col: Collector, computed: dict, review: dict | None = None) -> bytes:
    wb, _ = build_workbook(p, col, computed, review)
    buf = BytesIO()
    wb.save(buf)
    return buf.getvalue()
