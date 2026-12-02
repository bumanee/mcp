"""한/글(HWPX) 출력 — 「SW사업 계약 및 관리감독에 관한 지침」 [별지 제6호서식] 상세 요구사항 세부내용 작성표.

구성: 제목·문서 정보 → 요구사항 총괄표(구분·ID 부여규칙·요구사항 수) → 요구사항마다 별지6 작성표 1개.
별지6 기본 항목(분류·고유번호·명칭·상세설명[정의·세부내용]·산출정보·관련 요구사항·출처)에 엑셀과 같은 입력·출력 정보와
검증기준을 더한다(서식은 "사업 유형 및 특성에 따라 수정할 수 있음"). version="public"은 요구사항 출처 행과
검토용 안내를 뺀다(별표2 §3 — 공개본은 제안요청서에 그대로 붙인다).

만드는 방법(한/글 프로그램 없이 서버에서도 동작):
 ① python-hwpx로 제목·총괄표와 별지6 작성표 '원형' 1개를 만든다.
 ② lxml로 원형을 요구사항 수만큼 복제해 내용 칸만 채운다(python-hwpx는 셀 조작마다 격자를 다시 계산해 표 80개면 수 초가 걸린다).
 ③ python-hwpx는 병합으로 가려진 셀을 크기 0으로 남기는데 한/글은 그런 표를 첫 칸만 그린다 → 가려진 셀을 지운다.
 ④ 제목 칸(회색)은 가운데 정렬·굵게, 내용 칸은 왼쪽 정렬, 표 안쪽 여백, 표가 쪽을 넘어 이어지게(글자처럼 취급 해제).
"""
from __future__ import annotations

import copy
import io
import itertools
import re
import zipfile

from .data import category_names

HP = "http://www.hancom.co.kr/hwpml/2011/paragraph"
HH = "http://www.hancom.co.kr/hwpml/2011/head"
NS = {"hp": HP, "hh": HH}
TEXT_WIDTH = 42520            # A4·기본 여백(좌우 30mm)의 본문 폭(HWPUNIT)
LABEL_FILL = "#D9D9D9"
LEFT_PARA = "11"              # 기본 서식의 왼쪽 정렬·줄간격 130% 문단 모양
DOC_TITLE = "소프트웨어사업 상세 요구사항 세부내용 작성표"
DETAIL_ROW = 3                # 요구사항 상세설명(정의) 행 — 다음 행(세부내용)과 세로 병합
_CTRL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f]")


def _text(v) -> str:
    if v is None or v == "" or v == []:
        return "-"
    if isinstance(v, list):
        if v and isinstance(v[0], dict):
            v = ", ".join(str(x) for x in v)
        else:
            v = "\n".join(f"- {x}" for x in v)
    return _CTRL.sub("", str(v))


def _labels(version: str) -> list[tuple[str, str | None]]:
    rows = [("요구사항 분류", None), ("요구사항 고유번호", None), ("요구사항 명칭", None),
            ("요구사항\n상세설명", "정의"), ("", "세부내용"),
            ("입력 정보", None), ("출력 정보", None), ("산출정보", None), ("관련 요구사항", None), ("검증기준", None)]
    if version == "internal":
        rows.append(("요구사항 출처", None))
    return rows


def _values(r: dict, version: str, names: dict) -> list[str]:
    cat = names.get(r["category"], {}).get("name")
    related = r.get("related")
    vals = [f"{cat}({r['category']})" if cat else r["category"], r["req_id"], r["name"],
            r.get("definition"), r.get("details"), r.get("input"), r.get("output"), r.get("deliverables"),
            ", ".join(related) if isinstance(related, list) else related, r.get("acceptance")]
    if version == "internal":
        vals.append(r.get("source"))
    return [_text(v) for v in vals]


def build_hwpx(draft: dict, version: str = "internal", title: str = "") -> bytes:
    if version not in ("internal", "public"):
        raise ValueError("version은 internal 또는 public")
    from hwpx.document import HwpxDocument   # 무거운 의존성은 HWPX를 만들 때만 불러온다

    names = category_names()
    reqs = draft["requirements"]
    doc = HwpxDocument.new()
    line = doc.ensure_border_fill(border_color="#000000")
    bold = doc.ensure_run_style(bold=True)
    big = doc.ensure_run_style(bold=True, size=15)

    doc.add_paragraph("[별지 제6호서식 기반]", para_pr_id_ref=LEFT_PARA)
    doc.add_paragraph(DOC_TITLE, char_pr_id_ref=big, para_pr_id_ref=LEFT_PARA)   # 가운데 정렬은 다듬기에서
    info = [f"사업명: {title or '-'}", f"초안 ID: {draft.get('draft_id', '-')}",
            f"기능 선택 번호: {draft.get('selection_id') or '-'}",
            "공개본(요구사항 출처 제외)" if version == "public" else "내부본(요구사항 출처 포함)"]
    doc.add_paragraph(_text(" · ".join(info)), para_pr_id_ref=LEFT_PARA, char_pr_id_ref="0", inherit_style=False)
    doc.add_paragraph("")

    # 요구사항 총괄표
    doc.add_paragraph("요구사항 총괄표", char_pr_id_ref=bold, para_pr_id_ref=LEFT_PARA)
    summary = draft.get("summary_table") or []
    last = len(summary) + 1
    t = doc.add_table(last + 1, 3, width=TEXT_WIDTH, border_fill_id_ref=line)
    t.set_column_widths([20, 12, 8])
    summary_labels = {(0, 0), (0, 1), (0, 2), (last, 0)}
    for c, h in enumerate(["요구사항 구분", "ID 부여규칙", "요구사항 수"]):
        t.set_cell_text(0, c, h)
    for i, s in enumerate(summary, 1):
        t.set_cell_text(i, 0, f"{s['name']}({s['code']})")
        t.set_cell_text(i, 1, s["id_rule"])
        t.set_cell_text(i, 2, str(s["count"]))
    t.set_cell_text(last, 0, "합계")
    t.set_cell_text(last, 2, str(len(reqs)))
    for rc in summary_labels:
        t.set_cell_shading(*rc, LABEL_FILL)

    # 별지6 작성표 원형(내용 칸은 비워 둔다)
    rows = _labels(version)
    doc.add_paragraph("")
    tb = doc.add_table(len(rows), 3, width=TEXT_WIDTH, border_fill_id_ref=line)
    tb.set_column_widths([14, 10, 58])
    for i, (_a, b) in enumerate(rows):                  # 병합을 먼저 한다(뒤에 하면 글자가 사라짐)
        if b is None:
            tb.merge_cells(i, 0, i, 1)
    tb.merge_cells(DETAIL_ROW, 0, DETAIL_ROW + 1, 0)    # 요구사항 상세설명 = 정의 + 세부내용
    form_labels = set()
    for i, (a, b) in enumerate(rows):
        if a:
            tb.set_cell_text(i, 0, a, logical=True, split_paragraphs=True)
            tb.set_cell_shading(i, 0, LABEL_FILL)
            form_labels.add((i, 0))
        if b is not None:
            tb.set_cell_text(i, 1, b, logical=True)
            tb.set_cell_shading(i, 1, LABEL_FILL)
            form_labels.add((i, 1))
        tb.set_cell_text(i, 2, "", logical=True)

    doc.add_paragraph("* 소프트웨어사업의 유형 및 특성에 따라 수정할 수 있음(입력·출력 정보, 검증기준을 더함)",
                      para_pr_id_ref=LEFT_PARA)
    if draft.get("notice") and version == "internal":   # 검토용 안내는 내부본에만(공개본은 제안요청서에 그대로 붙인다)
        doc.add_paragraph("* " + _text(draft["notice"]), para_pr_id_ref=LEFT_PARA)

    contents = [_values(r, version, names) for r in reqs]
    return _finish(doc.to_bytes(), summary_labels, form_labels, contents, bold)


# ---------------------------------------------------------------- 다듬기(lxml)
def _add_center_para(header: bytes) -> tuple[bytes, str]:
    """왼쪽 정렬 문단 모양(LEFT_PARA)을 복제해 가운데 정렬 문단 모양을 추가하고 그 ID를 돌려준다."""
    from lxml import etree
    root = etree.fromstring(header)
    props = root.find(".//hh:paraProperties", NS)
    items = props.findall("hh:paraPr", NS)
    base = next(p for p in items if p.get("id") == LEFT_PARA)
    new_id = str(max(int(p.get("id")) for p in items) + 1)
    clone = copy.deepcopy(base)
    clone.set("id", new_id)
    for al in clone.iter(f"{{{HH}}}align"):
        al.set("horizontal", "CENTER")
    props.append(clone)
    props.set("itemCnt", str(len(items) + 1))
    return etree.tostring(root, xml_declaration=True, encoding="UTF-8", standalone=True), new_id


def _tidy_table(tbl, labels: set[tuple[int, int]], bold: str, center: str) -> None:
    pos = tbl.find("hp:pos", NS)                        # 글자처럼 취급하면 표가 쪽을 못 넘겨 표마다 새 쪽이 된다
    if pos is not None:
        pos.set("treatAsChar", "0")
    im = tbl.find("hp:inMargin", NS)
    if im is not None:
        im.set("left", "510"); im.set("right", "510"); im.set("top", "283"); im.set("bottom", "283")
    for tc in list(tbl.iterfind(".//hp:tc", NS)):
        sz = tc.find("hp:cellSz", NS)
        if sz is not None and sz.get("width") == "0" and sz.get("height") == "0":
            tc.getparent().remove(tc)                   # 병합으로 가려진 셀
            continue
        addr = tc.find("hp:cellAddr", NS)
        is_label = (int(addr.get("rowAddr")), int(addr.get("colAddr"))) in labels
        for p in tc.iterfind(".//hp:p", NS):
            p.set("paraPrIDRef", center if is_label else LEFT_PARA)
            if is_label:
                for run in p.iterfind("hp:run", NS):
                    run.set("charPrIDRef", bold)


def _fill_cell(tc, text: str, ids) -> None:
    """내용 칸의 문단을 text의 줄 수만큼 다시 만든다(첫 문단을 본으로)."""
    sub = tc.find("hp:subList", NS)
    paras = sub.findall("hp:p", NS)
    proto = paras[0]
    for p in paras:
        sub.remove(p)
    for line in text.split("\n"):
        p = copy.deepcopy(proto)
        p.set("id", str(next(ids)))
        for extra in p.findall("hp:linesegarray", NS):
            p.remove(extra)
        runs = p.findall("hp:run", NS)
        for extra in runs[1:]:
            p.remove(extra)
        run = runs[0]
        for child in list(run):
            run.remove(child)
        t = run.makeelement(f"{{{HP}}}t", {})
        t.text = line
        run.append(t)
        sub.append(p)


def _fix_section(xml: bytes, summary_labels, form_labels, contents: list[list[str]], bold: str, center: str) -> bytes:
    from lxml import etree
    root = etree.fromstring(xml)
    for p in root.iterfind("hp:p", NS):                 # 문서 제목 문단만 가운데 정렬
        if "".join(p.itertext()).strip() == DOC_TITLE:
            p.set("paraPrIDRef", center)
    tables = list(root.iterfind(".//hp:tbl", NS))
    summary, form = tables[0], tables[1]
    _tidy_table(summary, summary_labels, bold, center)
    _tidy_table(form, form_labels, bold, center)

    # 원형 작성표를 품은 본문 문단과 그 앞 빈 문단을 요구사항 수만큼 복제한다
    holder = form
    while holder.getparent() is not root:
        holder = holder.getparent()
    spacer = holder.getprevious()
    ids = itertools.count(2_000_000_000)
    tbl_ids = itertools.count(1_800_000_000)
    anchor = holder
    for values in contents:
        sp = copy.deepcopy(spacer)
        sp.set("id", str(next(ids)))
        block = copy.deepcopy(holder)
        block.set("id", str(next(ids)))
        tbl = block.find(".//hp:tbl", NS)
        tbl.set("id", str(next(tbl_ids)))
        for tc in tbl.iterfind(".//hp:tc", NS):
            addr = tc.find("hp:cellAddr", NS)
            if addr.get("colAddr") == "2":
                _fill_cell(tc, values[int(addr.get("rowAddr"))], ids)
        anchor.addnext(sp)
        sp.addnext(block)
        anchor = block
    root.remove(spacer)
    root.remove(holder)
    return etree.tostring(root, xml_declaration=True, encoding="UTF-8", standalone=True)


def _finish(data: bytes, summary_labels, form_labels, contents, bold: str) -> bytes:
    src = zipfile.ZipFile(io.BytesIO(data))
    header, center = _add_center_para(src.read("Contents/header.xml"))
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as z:
        for info in src.infolist():                     # mimetype을 맨 앞·무압축으로 두는 원래 순서·방식 유지
            body = src.read(info.filename)
            if info.filename == "Contents/header.xml":
                body = header
            elif info.filename == "Contents/section0.xml":
                body = _fix_section(body, summary_labels, form_labels, contents, bold, center)
            z.writestr(info, body)
    return out.getvalue()
