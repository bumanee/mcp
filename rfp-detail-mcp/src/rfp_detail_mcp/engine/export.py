"""엑셀 출력 — 0_안내 / 1_요구사항총괄표 / 2_요구사항목록 / 3_상세작성표(별지6) / 4_FP추적표 / 5_확인필요.

version="public": 요구사항 출처 열을 뺀다(별표2 §3 — 출처는 변경관리용, 제안요청서에는 명시하지 않음).
셀 값은 수식으로 해석되지 않도록 '=' '+' '-' '@'로 시작하면 작은따옴표를 붙인다(ai-budget-mcp와 같은 방어).
"""
from __future__ import annotations

from io import BytesIO

from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side

HEAD = PatternFill("solid", fgColor="D9D9D9")
LABEL = PatternFill("solid", fgColor="F2F2F2")
WARN = PatternFill("solid", fgColor="FFF2CC")
THIN = Side(style="thin", color="999999")
BOX = Border(left=THIN, right=THIN, top=THIN, bottom=THIN)
WRAP = Alignment(wrap_text=True, vertical="top")
BOLD = Font(bold=True)


def _safe(v):
    if isinstance(v, list):
        v = "\n".join(f"- {x}" for x in v) if v and not isinstance(v[0], dict) else ", ".join(map(str, v))
    if isinstance(v, str) and v[:1] in ("=", "+", "-", "@") and not v.startswith("- "):
        return "'" + v
    return v


def _table(ws, header, rows, widths):
    ws.append(header)
    for c in ws[1]:
        c.font, c.fill, c.border, c.alignment = BOLD, HEAD, BOX, WRAP
    for r in rows:
        ws.append([_safe(x) for x in r])
    for row in ws.iter_rows(min_row=2):
        for c in row:
            c.border, c.alignment = BOX, WRAP
    for i, w in enumerate(widths):
        ws.column_dimensions[chr(65 + i)].width = w
    ws.freeze_panes = "A2"


def build_xlsx(draft: dict, version: str = "internal", title: str = "") -> bytes:
    if version not in ("internal", "public"):
        raise ValueError("version은 internal 또는 public")
    reqs = draft["requirements"]
    wb = Workbook()

    ws = wb.active
    ws.title = "0_안내"
    lines = [
        ("사업명", title or "-"), ("초안 ID", draft.get("draft_id")), ("사업 유형", draft.get("project_type")),
        ("기능 선택 번호", draft.get("selection_id") or "-"),
        ("예산 초안 ID(ai-budget)", draft.get("budget_draft_id") or "-"),
        ("버전", "공개본(출처 제외)" if version == "public" else "내부본(출처 포함)"),
        ("요구사항 수", len(reqs)), ("확인필요 목표값", len(draft.get("to_confirm", []))),
        ("미답 질문", len(draft.get("questions", []))),
        ("근거", "소프트웨어 진흥법 제44조②, 과기정통부 고시 제2023-15호 제11조(별표2·별지6), 행안부 고시 제2025-1호 제15~17조"),
        ("고지", draft.get("notice", "")),
    ]
    for k, v in lines:
        ws.append([k, _safe(v)])
    if draft.get("questions"):
        ws.append([])
        ws.append(["확인 질문", "질문"])
        for q in draft["questions"]:
            ws.append([q["key"], q["question"]])
    for row in ws.iter_rows():
        for c in row:
            c.alignment = WRAP
        row[0].font, row[0].fill = BOLD, LABEL
    ws.column_dimensions["A"].width, ws.column_dimensions["B"].width = 18, 110

    ws = wb.create_sheet("1_요구사항총괄표")
    _table(ws, ["요구사항 구분", "영문", "ID 부여규칙", "요구사항 수"],
           [[s["name"], s["name_en"], s["id_rule"], s["count"]] for s in draft["summary_table"]] +
           [["합계", "", "", sum(s["count"] for s in draft["summary_table"])]], [26, 36, 14, 12])

    ws = wb.create_sheet("2_요구사항목록")
    hdr = ["고유번호", "분류", "명칭", "정의", "산출정보", "관련 요구사항", "검증기준", "상태"] + (["출처"] if version == "internal" else [])
    rows = []
    for r in reqs:
        row = [r["req_id"], r["category"], r["name"], r["definition"], r["deliverables"], r["related"], r.get("acceptance", ""), r["status"]]
        if version == "internal":
            row.append(r.get("source", ""))
        rows.append(row)
    _table(ws, hdr, rows, [10, 7, 30, 40, 30, 22, 36, 9, 24])
    for row in ws.iter_rows(min_row=2):
        if row[7].value == "확인필요":
            row[7].fill = WARN

    ws = wb.create_sheet("3_상세작성표")
    ws.column_dimensions["A"].width, ws.column_dimensions["B"].width, ws.column_dimensions["C"].width = 14, 10, 90
    for r in reqs:
        block = [("요구사항 분류", r["category"]), ("요구사항 고유번호", r["req_id"]), ("요구사항 명칭", r["name"]),
                 ("상세설명", "정의", r["definition"]), ("", "세부내용", r["details"]),
                 ("입력 정보", r.get("input", "-")), ("출력 정보", r.get("output", "-")),
                 ("산출정보", r["deliverables"]), ("관련 요구사항", r["related"] or "-"),
                 ("검증기준", r.get("acceptance") or "-")]
        if version == "internal":
            block.append(("요구사항 출처", r.get("source", "")))
        start = ws.max_row + 2 if ws.max_row > 1 else 1
        for i, item in enumerate(block):
            rr = start + i
            if len(item) == 3:
                ws.cell(rr, 1, item[0]); ws.cell(rr, 2, item[1]); ws.cell(rr, 3, _safe(item[2]))
            else:
                ws.cell(rr, 1, item[0]); ws.merge_cells(start_row=rr, start_column=1, end_row=rr, end_column=2)
                ws.cell(rr, 3, _safe(item[1]))
            for c in range(1, 4):
                cell = ws.cell(rr, c)
                cell.border, cell.alignment = BOX, WRAP
                if c < 3:
                    cell.font, cell.fill = BOLD, LABEL
        ws.merge_cells(start_row=start + 3, start_column=1, end_row=start + 4, end_column=1)

    ws = wb.create_sheet("4_FP추적표")
    _table(ws, ["요구사항 고유번호", "요구사항 명칭", "기능 유형", "수량", "기능(Level 4)"],
           [[x["req_id"], x["name"], x["type"], x["qty"], x["function"]] for x in draft.get("fp_trace", [])], [14, 30, 10, 8, 50])
    ws.append([])
    ws.append(["유형별 합계"] + [f"{k} {v}" for k, v in sorted(draft.get("fp_totals", {}).items())])

    ws = wb.create_sheet("5_확인필요")
    _table(ws, ["요구사항 고유번호", "지표", "참고값", "참고값 근거", "확정값(기재)"],
           [[t["req_id"], t["metric"], t["reference"] or "(관찰값 없음 — 발주기관 결정)", t["basis"], ""] for t in draft.get("to_confirm", [])],
           [14, 36, 26, 50, 18])

    buf = BytesIO()
    wb.save(buf)
    return buf.getvalue()
