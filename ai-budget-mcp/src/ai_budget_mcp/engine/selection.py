"""기능 선택 번호 — ai-budget-mcp와 rfp-detail-mcp가 '같은 기능 선택'에서 나온 결과인지 맞춰 보는 공통 번호.

두 서버에 같은 파일이 있다(ai_budget_mcp·rfp_detail_mcp의 engine/selection.py가 내용이 같아야 한다 — 양쪽 테스트가 같은 기대값을 확인).
같은 카탈로그 버전에서 기능 선택(템플릿·이름·서브시스템·대상 목록 또는 개수)이 같으면 같은 번호가 나온다.
계획서 근거(src)와 AI 과업 규모(size, 예산 전용)는 번호에 넣지 않고, 기능의 순서도 무시한다.
"""
from __future__ import annotations

import hashlib
import json


def _get(f, key, default=None):
    return f.get(key, default) if isinstance(f, dict) else getattr(f, key, default)


def selection_id(features, catalog_version: str) -> str | None:
    """features: dict 또는 template·name·sub·items·count 속성을 가진 객체의 목록. 비어 있으면 None."""
    if not features:
        return None
    rows = []
    for f in features:
        items = [str(x).strip() for x in (_get(f, "items") or [])]
        rows.append({
            "t": str(_get(f, "template", "")).strip(),
            "n": str(_get(f, "name", "") or "").strip(),
            "s": str(_get(f, "sub", "") or "").strip(),
            "i": items,
            "c": len(items) if items else int(_get(f, "count", 1) or 1),
        })
    rows.sort(key=lambda r: json.dumps(r, ensure_ascii=False, sort_keys=True))
    body = json.dumps(rows, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return f"SEL-{catalog_version}-{hashlib.sha256(body.encode()).hexdigest()[:12]}"
