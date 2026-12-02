"""보정계수(연계·성능·운영환경·보안) 확정 여부 판정.

근거 없이 적용한 계수는 '미확정'으로 보고, 확정 전에는 결과에 범위(수준 1~5로 다시 계산한 값)를 함께 제시한다.
네 계수가 함께 움직이면 개발비가 −27%~+57%(가이드 표3-24: 0.88~1.12 × 0.91~1.09 × 0.94~1.19 × 0.97~1.08)까지 달라지므로
'금액 영향이 작은 항목'으로 다루지 않는다.

- 확정: fp.level_basis[키]에 계획서 근거가 있거나, 사용자가 중립값 가정을 승인해 '가정 승인'으로 기록한 경우
- 미확정: 근거가 비어 있거나 '미확정' 표시가 남아 있는 경우(초안이 근거 없이 중립값을 넣으면 '미확정'으로 적는다)
"""
from __future__ import annotations

from ..schema import FPInput

FACTOR_KEYS = ("link", "perf", "env", "sec")
LABELS = {"link": "연계복잡성", "perf": "성능", "env": "운영환경", "sec": "보안성"}
NEUTRAL = {"link": 3, "perf": 3, "env": 2, "sec": 2}     # 계수 1.00인 수준
RANGE_TEXT = {"link": "0.88~1.12(±12%)", "perf": "0.91~1.09(±9%)", "env": "0.94~1.19(−6~+19%)", "sec": "0.97~1.08(−3~+8%)"}
UNCONFIRMED_MARK = "미확정"
APPROVED_MARK = "가정 승인"


def unconfirmed_basis(key: str) -> str:
    return (f"{UNCONFIRMED_MARK} — 근거 없음, 중립값 수준{NEUTRAL[key]}(계수 1.00) 임시 적용. "
            f"계획서 근거를 찾거나 사용자에게 수준을 확인할 것(중립값을 그대로 쓰려면 사용자 승인 후 '{APPROVED_MARK}: 사유'로 기록)")


def unconfirmed_levels(fp: FPInput) -> list[str]:
    """근거 없이 적용된 보정계수 키. 단일 보정계수(factor_override)는 R09 오류로 따로 다룬다."""
    if fp.factor_override is not None:
        return []
    if fp.levels is None:
        return list(FACTOR_KEYS)
    out = []
    for k in FACTOR_KEYS:
        b = (fp.level_basis.get(k) or "").strip()
        if not b or UNCONFIRMED_MARK in b:
            out.append(k)
    return out


def labels(keys) -> str:
    return "·".join(LABELS[k] for k in keys)
