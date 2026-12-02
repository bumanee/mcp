"""입력 지문(R-8) — 금액에 영향을 주는 입력만 정규화해 해시한다.

같은 지문이면 같은 금액(같은 엔진·기준 버전에서). 이름·근거 문구·출처 표기·순서처럼 금액과 무관한 차이는 지문을 바꾸지 않아,
LLM마다 기능 이름을 다르게 적어도 숫자가 같으면 지문이 같다. 지문이 다르면 sections에서 어느 영역이 다른지 바로 보인다.
"""
from __future__ import annotations

import hashlib
import json

from .. import __version__
from ..schema import Project

# 금액 계산에 쓰이지 않는 표기·근거 항목
_TEXT_KEYS = {"name", "note", "src", "sub", "basis", "spec", "unit", "evidence", "overlap_basis", "catalog_ref",
              "plan_source", "level_basis", "period", "quoted", "staff",
              "standards_year", "confirm_id", "answer", "selection_id"}
SECTIONS = ("project", "fp", "ai_work", "infra", "commercial_sw", "hardware", "ops")


def _norm(v, key: str = ""):
    if isinstance(v, dict):
        if key == "users":   # 그룹 이름은 금액과 무관, 인원만
            return sorted(float(x) for x in v.values())
        return {k: _norm(x, k) for k, x in sorted(v.items()) if k not in _TEXT_KEYS}
    if isinstance(v, list):
        items = [_norm(x) for x in v]
        if items and all(isinstance(x, dict) for x in items):   # 기능·과업·자원 목록은 순서 무관
            items.sort(key=lambda x: json.dumps(x, sort_keys=True, ensure_ascii=False))
        return items
    if isinstance(v, float) and v.is_integer():
        return int(v)   # 10과 10.0을 같게
    return v


def _h(obj) -> str:
    body = json.dumps(obj, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(body.encode()).hexdigest()


def fingerprint(p: Project, std_meta: dict) -> dict:
    d = p.model_dump(mode="json")
    sections = {s: _h(_norm(d.get(s)))[:8] for s in SECTIONS}
    engine = {"engine": __version__, "standards": f"{std_meta.get('year')}/{std_meta.get('version')}"}
    total = _h({"sections": sections, **engine})[:16]
    return {"value": "-".join(total[i:i + 4] for i in range(0, 16, 4)).upper(),
            "sections": sections, **engine,
            "note": "금액에 영향을 주는 입력만 해시(이름·근거 문구·순서 제외). 지문이 같으면 금액이 같습니다. "
                    "다르면 sections에서 다른 영역을 확인하세요."}
