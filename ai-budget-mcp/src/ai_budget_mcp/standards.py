"""기준 데이터(공표값·가정값) 로더.

값마다 출처(source)·원문대조 여부(verified)·적용기간(valid_from/to)을 함께 들고 다니며,
계산에 쓰인 미검증 항목은 결과 경고로 올라간다.
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from functools import lru_cache
from importlib import resources
from typing import Any

DATA_PKG = "ai_budget_mcp.data"
DEFAULT_YEAR = 2026

NOTICE = (
    "본 결과는 「SW사업 대가산정 가이드」 등 공표 기준을 적용한 예산 기획용 추정 초안이며, "
    "공식 대가산정·과업심의 결과를 대체하지 않습니다. 단가·계수는 적용 시점의 공표 원문과 견적으로 확인하십시오."
)


def _read_json(name: str) -> dict:
    return json.loads(resources.files(DATA_PKG).joinpath(name).read_text(encoding="utf-8"))


def available_years() -> list[int]:
    years = []
    for p in resources.files(DATA_PKG).iterdir():
        n = p.name
        if n.startswith("standards_") and n.endswith(".json"):
            years.append(int(n[len("standards_"):-len(".json")]))
    return sorted(years)


@dataclass(frozen=True)
class Standards:
    year: int
    version: str
    raw: dict
    jobs: dict[str, int]
    assumptions: dict
    job_meta: dict[str, dict] = field(default_factory=dict)

    def item(self, key: str) -> dict:
        return self.raw["items"][key]

    def value(self, key: str) -> Any:
        return self.raw["items"][key]["value"]

    @property
    def fp_unit_price(self) -> int:
        return int(self.value("fp_unit_price"))

    @property
    def fp_weights(self) -> dict[str, float]:
        return self.value("fp_weights")

    @property
    def adjust_factors(self) -> dict:
        return self.value("adjust_factors")

    def default_price(self, key: str) -> float:
        return self.assumptions["prices"][key]["value"]

    def meta(self) -> dict:
        return {"year": self.year, "version": self.version,
                "valid_from": self.raw.get("valid_from"), "valid_to": self.raw.get("valid_to")}


@lru_cache(maxsize=8)
def load(year: int | None = None) -> Standards:
    year = year or max(available_years(), default=DEFAULT_YEAR)  # 생략 시 제공되는 가장 최신 기준
    if year not in available_years():
        raise ValueError(f"{year}년 기준 데이터가 없습니다. 제공 연도: {available_years()}")
    raw = _read_json(f"standards_{year}.json")
    jobs_raw = _read_json(f"jobs_{year}.json")
    jobs = {j["job"]: int(j["monthly"]) for j in jobs_raw["jobs"]}
    return Standards(year=year, version=raw["version"], raw=raw, jobs=jobs,
                     assumptions=_read_json("assumptions_default.json"),
                     job_meta={j["job"]: j for j in jobs_raw["jobs"]})


@dataclass
class Collector:
    """계산 중 쓰인 기준 항목과 경고를 모은다."""
    std: Standards
    used: set[str] = field(default_factory=set)
    warnings: list[str] = field(default_factory=list)

    def use(self, *keys: str) -> None:
        self.used.update(keys)

    def warn(self, msg: str) -> None:
        if msg not in self.warnings:
            self.warnings.append(msg)

    def unverified(self) -> list[str]:
        out = []
        for k in sorted(self.used):
            it = self.std.item(k)
            if not it.get("verified"):
                out.append(f"원문 미대조: {it['label']} — {it.get('remark') or '공표 원문 대조 필요'}")
        return out


def envelope(result: Any, col: Collector | None, std: Standards) -> dict:
    """모든 도구 결과의 공통 포장: 고지문·기준 버전·경고."""
    warnings = []
    if col is not None:
        warnings = col.unverified() + col.warnings
    return {"notice": NOTICE, "standards": std.meta(), "warnings": warnings, "result": result}
