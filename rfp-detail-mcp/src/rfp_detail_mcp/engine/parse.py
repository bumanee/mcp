"""추출 텍스트에서 '요구사항 작성표'(별지6) 블록을 뽑는다.

HWPX 추출본: '| 라벨 | 값 |' 행 / HWP 추출본: 라벨과 값이 줄 단위로 번갈아 나옴 → 둘 다 토큰열로 바꿔 같은 상태기계로 처리.
"""
import re

LABELS = {
    "요구사항분류": "category_text", "요구사항고유번호": "req_id", "요구사항명칭": "name",
    "요구사항ID": "req_id", "요구사항번호": "req_id", "고유번호": "req_id", "요구사항명": "name",
    "정의": "definition", "세부내용": "details", "산출정보": "deliverables", "산출물": "deliverables",
    "관련요구사항": "related", "요구사항출처": "source",
    "입력정보": "input", "출력정보": "output", "검증기준": "acceptance", "수용기준": "acceptance",
}
SKIP = {"요구사항상세설명", "요구사항상세설명정의", "요구사항", "상세설명", "요구사항상세"}
CAT_BY_TEXT = [
    ("SFR", r"기능"), ("PER", r"성능"), ("ECR", r"장비|구성"), ("INR", r"인터페이스"),
    ("DAR", r"데이터"), ("TER", r"테스트|시험"), ("SER", r"보안"), ("QUR", r"품질"),
    ("COR", r"제약"), ("PMR", r"관리"), ("PSR", r"지원"), ("CNR", r"컨설팅"), ("ENR", r"공사"),
]
STD = {"SFR", "PER", "ECR", "INR", "DAR", "TER", "SER", "QUR", "COR", "PMR", "PSR", "MPR", "MHR", "CNR", "ENR"}


def _norm(s):
    return re.sub(r"[\s·:()（）]", "", s)


def tokens(text):
    out = []
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        if line.startswith("|") and line.endswith("|"):
            out.extend(c.strip() for c in line.strip("|").split("|") if c.strip())
        else:
            out.append(line)
    # HWP 셀 안에서 줄바꿈된 라벨('세부'/'내용', '관련'/'요구사항') 합치기
    merged, i = [], 0
    while i < len(out):
        if i + 1 < len(out) and len(out[i]) <= 6 and _norm(out[i] + out[i + 1]) in LABELS \
                and _norm(out[i]) not in LABELS:
            merged.append(out[i] + out[i + 1]); i += 2
        else:
            merged.append(out[i]); i += 1
    return merged


def label_of(tok):
    n = _norm(tok)
    if n in SKIP:
        return "skip"
    if n in LABELS:
        return LABELS[n]
    return None


def category_of(req_id, cat_text):
    m = re.match(r"([A-Z]{2,4})", req_id or "")
    prefix = m.group(1) if m else ""
    if prefix in STD:
        return prefix, prefix
    for code, pat in CAT_BY_TEXT:
        if re.search(pat, cat_text or ""):
            return code, prefix
    return "UNK", prefix


def parse(text):
    toks = tokens(text)
    blocks, cur, field = [], None, None
    for tok in toks:
        lab = label_of(tok)
        if lab == "skip":
            continue
        if lab:
            if lab in ("category_text", "req_id") and cur is not None and lab in cur:
                if re.search(r"[A-Z]{2,4}[-_ ]?\d", cur.get("req_id", "")[:20]):
                    blocks.append(cur); cur = None
                else:  # 번호 없이 쌓인 요약표 머리글 → 버리고 분류만 살림
                    cur = {k: v for k, v in cur.items() if k == "category_text" and lab != k}
            if cur is None:
                if lab not in ("category_text", "req_id"):
                    field = None  # 요약표 머리글 등 블록 밖 라벨은 무시
                    continue
                cur = {}
            field = lab
            cur.setdefault(field, "")
            continue
        if cur is not None and field:
            cur[field] = (cur[field] + " " + tok).strip() if cur[field] else tok
            if field in ("req_id",) and len(cur[field]) > 40:
                field = None
    if cur:
        blocks.append(cur)
    reqs = []
    for b in blocks:
        rid = re.search(r"[A-Z]{2,4}[-_ ]?\d{1,4}", b.get("req_id", ""))
        if not rid:
            continue
        b["req_id"] = rid.group(0).replace(" ", "-").replace("_", "-")
        b["cat"], b["prefix"] = category_of(b["req_id"], b.get("category_text", ""))
        reqs.append(b)
    return reqs
