"""패키지 데이터 로더(읽기 전용, 캐시)."""
from __future__ import annotations

import json
from functools import lru_cache
from importlib import resources


@lru_cache(maxsize=None)
def load(name: str) -> dict:
    return json.loads(resources.files("rfp_detail_mcp.data").joinpath(name).read_text(encoding="utf-8"))


def standards() -> dict:
    return load("rfp_standards.json")


def templates() -> dict:
    return load("requirement_templates.json")


def catalog() -> dict:
    return load("feature_templates.json")


def ai_extensions() -> dict:
    return load("ai_extensions.json")


def benchmarks() -> dict:
    return load("ai_benchmarks.json")


def legal() -> dict:
    return load("legal_basis.json")


CATEGORY_ORDER = ["SFR", "PER", "ECR", "CLD", "INR", "DAR", "TER", "SER", "QUR", "COR", "PMR", "PSR", "MPR", "MHR", "CNR", "ENR"]


def category_names() -> dict[str, dict]:
    out = {c["code"]: {"name": c["name"], "name_en": c["name_en"]} for c in standards()["categories"]}
    out["CLD"] = {"name": "클라우드 서비스 요구사항", "name_en": "Cloud Service Requirement"}
    return out
