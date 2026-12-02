"""엑셀 ROUND/ROUNDUP과 같은 결과를 내는 반올림.

엑셀은 15자리 유효숫자로 정리한 뒤 반올림하므로(630×0.1 → 63), 부동소수 잔차를 같은 방식으로 지운다.
금액은 모두 원 단위 정수로 돌려준다.
"""
from __future__ import annotations

from decimal import ROUND_HALF_UP, ROUND_UP, Decimal


def _dec(x: float | int) -> Decimal:
    if isinstance(x, int):
        return Decimal(x)
    return Decimal(f"{float(x):.15g}")


def xround(x: float | int, digits: int = 0) -> float:
    """엑셀 ROUND (0에서 먼 쪽으로 반올림)."""
    return float(_dec(x).quantize(Decimal(1).scaleb(-digits), rounding=ROUND_HALF_UP))


def xroundup(x: float | int, digits: int = 0) -> float:
    """엑셀 ROUNDUP (0에서 먼 쪽으로 올림)."""
    return float(_dec(x).quantize(Decimal(1).scaleb(-digits), rounding=ROUND_UP))


def won(x: float | int) -> int:
    """원 단위 정수 반올림."""
    return int(xround(x, 0))
