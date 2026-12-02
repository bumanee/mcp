"""짧은 다운로드 링크 저장소(선택) — Redis(접속 주소 REDIS_URL) 또는 Upstash Redis REST API.

긴 암호화 링크(2~3천 자)는 LLM이 옮겨 적다 깨지거나, 링크 대신 엑셀을 새로 만들어 버리는 원인이 된다.
저장소가 연결돼 있으면 암호화된 토큰을 짧은 코드(/d/<코드>)로 1시간 보관하고, 없으면 기존 긴 링크를 쓴다.

- 보관하는 값은 이미 암호화된 토큰뿐이다(열쇠는 서버 비밀값). 엑셀 파일은 저장하지 않고 열 때마다 다시 만든다.
- 접속 정보는 Vercel Storage 연결 시 자동으로 들어오는 환경변수를 읽는다:
  KV_REST_API_URL·KV_REST_API_TOKEN, UPSTASH_REDIS_REST_URL·UPSTASH_REDIS_REST_TOKEN(REST) 또는 REDIS_URL·KV_URL(접속 주소).
- 저장소 오류는 링크 생성 실패로 끝내지 않고 긴 링크로 대체한다(가용성 우선).
"""
from __future__ import annotations

import logging
import os
import re
import secrets

import httpx

log = logging.getLogger("ai_budget_mcp")
PREFIX = "aib:link:"
CODE_RE = re.compile(r"^[A-Za-z0-9_-]{10,32}$")
TIMEOUT = 3.0


class LinkStore:
    def __init__(self, url: str, token: str):
        self.url, self.token = url.rstrip("/"), token

    def _cmd(self, *args) -> object:
        r = httpx.post(self.url, json=[str(a) for a in args], timeout=TIMEOUT,
                       headers={"Authorization": f"Bearer {self.token}"})
        r.raise_for_status()
        body = r.json()
        if "error" in body:
            raise RuntimeError(body["error"])
        return body.get("result")

    def put(self, value: str, ttl: int) -> str | None:
        """값을 보관하고 짧은 코드를 돌려준다. 실패하면 None."""
        for _ in range(3):   # 코드 충돌 시 다시 뽑는다(NX)
            code = secrets.token_urlsafe(9)   # 12자
            try:
                if self._cmd("SET", PREFIX + code, value, "EX", ttl, "NX") == "OK":
                    return code
            except (httpx.HTTPError, RuntimeError, ValueError) as e:
                log.warning("짧은 링크 저장 실패 — 긴 링크로 대체: %s", type(e).__name__)
                return None
        return None

    def get(self, code: str) -> str | None:
        if not CODE_RE.match(code or ""):
            return None
        try:
            v = self._cmd("GET", PREFIX + code)
        except (httpx.HTTPError, RuntimeError, ValueError) as e:
            log.warning("짧은 링크 조회 실패: %s", type(e).__name__)
            return None
        return v if isinstance(v, str) else None


class RedisURLStore:
    """redis://·rediss:// 접속 주소로 쓰는 저장소(Vercel Storage의 Redis 연결이 REDIS_URL만 줄 때)."""

    def __init__(self, url: str):
        import redis   # 저장소를 쓸 때만 필요
        self._errors = (redis.RedisError, OSError, ValueError)
        self.client = redis.Redis.from_url(url, socket_timeout=TIMEOUT, socket_connect_timeout=TIMEOUT,
                                           decode_responses=True)

    def put(self, value: str, ttl: int) -> str | None:
        for _ in range(3):
            code = secrets.token_urlsafe(9)
            try:
                if self.client.set(PREFIX + code, value, ex=ttl, nx=True):
                    return code
            except self._errors as e:
                log.warning("짧은 링크 저장 실패 — 긴 링크로 대체: %s", type(e).__name__)
                return None
        return None

    def get(self, code: str) -> str | None:
        if not CODE_RE.match(code or ""):
            return None
        try:
            v = self.client.get(PREFIX + code)
        except self._errors as e:
            log.warning("짧은 링크 조회 실패: %s", type(e).__name__)
            return None
        return v if isinstance(v, str) else None


def link_store() -> LinkStore | RedisURLStore | None:
    """환경변수가 있으면 저장소, 없으면 None(긴 링크 사용). REST 방식을 먼저 본다."""
    for u, t in (("KV_REST_API_URL", "KV_REST_API_TOKEN"), ("UPSTASH_REDIS_REST_URL", "UPSTASH_REDIS_REST_TOKEN")):
        url, tok = os.environ.get(u, "").strip(), os.environ.get(t, "").strip()
        if url and tok:
            return LinkStore(url, tok)
    for k in ("REDIS_URL", "KV_URL"):
        url = os.environ.get(k, "").strip()
        if url.startswith(("redis://", "rediss://")):
            try:
                return RedisURLStore(url)
            except (ImportError, ValueError) as e:
                log.warning("Redis 접속 주소를 쓸 수 없어 긴 링크 사용: %s", type(e).__name__)
                return None
    return None
