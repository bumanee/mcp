"""원격(Streamable HTTP) 배포용 보호 장치 — ai-budget-mcp와 같은 방식.

- AccessGate: 운영자 토큰(MCP_ACCESS_TOKEN) 또는 공개 모드(MCP_PUBLIC_ACCESS=1). 둘 다 없으면 원격 /mcp를 닫는다.
- PublicLimiter: 공개 요청의 인스턴스당 분당·하루 상한.
- 다운로드 링크: 초안 입력을 압축·암호화한 1시간 유효 토큰. 서버에는 파일을 남기지 않는다(무상태).
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import logging
import os
import time
import zlib

from starlette.responses import JSONResponse

log = logging.getLogger("rfp_detail_mcp")
ON_VERCEL = bool(os.environ.get("VERCEL"))
LINK_TTL = 3600
LINK_MAX_CHARS = 16000
DEFAULT_CLIENT_ORIGINS = ("https://claude.ai", "https://chatgpt.com", "https://chat.openai.com")


def env_int(name: str, default: int) -> int:
    try:
        return int(os.environ.get(name, default))
    except ValueError:
        return default


def env_list(name: str) -> list[str]:
    return [x.strip() for x in os.getenv(name, "").split(",") if x.strip()]


def deploy_hosts() -> list[str]:
    """허용 Host — RFP_DETAIL_ALLOWED_HOSTS + Vercel이 알려주는 배포 도메인."""
    hosts = env_list("RFP_DETAIL_ALLOWED_HOSTS")
    if ON_VERCEL:
        hosts += [os.environ[k] for k in ("VERCEL_PROJECT_PRODUCTION_URL", "VERCEL_URL", "VERCEL_BRANCH_URL")
                  if os.environ.get(k)]
    return list(dict.fromkeys(h.removeprefix("https://").removeprefix("http://").rstrip("/") for h in hosts))


# ------------------------------------------------------------------ 다운로드 링크
def _fernet():
    secret = os.environ.get("RFP_DETAIL_LINK_SECRET", "").strip() or os.environ.get("MCP_ACCESS_TOKEN", "").strip()
    if not secret:
        return None
    from cryptography.fernet import Fernet
    return Fernet(base64.urlsafe_b64encode(hashlib.sha256(b"rfp-detail-link:" + secret.encode()).digest()))


def make_token(payload_json: str) -> str | None:
    f = _fernet()
    if f is None:
        return None
    tok = f.encrypt(zlib.compress(payload_json.encode(), 9)).decode()
    return tok if len(tok) <= LINK_MAX_CHARS else None


def read_token(tok: str) -> str | None:
    f = _fernet()
    if f is None or not tok or len(tok) > LINK_MAX_CHARS:
        return None
    from cryptography.fernet import InvalidToken
    try:
        return zlib.decompress(f.decrypt(tok.encode(), ttl=LINK_TTL)).decode()
    except (InvalidToken, zlib.error, ValueError):
        return None


# ------------------------------------------------------------------ 접근 제어
class PublicLimiter:
    """공개 요청의 서버 전체 상한 — 분당(토큰 버킷)과 하루(한국 시각 자정 초기화). 인스턴스당. 0이면 끔."""

    def __init__(self, per_minute: int, per_day: int):
        self.per_minute, self.per_day = per_minute, per_day
        self.tokens, self.last = float(per_minute), time.monotonic()
        self.day, self.count = self._today(), 0

    @staticmethod
    def _today() -> str:
        return time.strftime("%Y-%m-%d", time.gmtime(time.time() + 9 * 3600))

    def check(self) -> str | None:
        today = self._today()
        if today != self.day:
            self.day, self.count = today, 0
        if self.per_day and self.count >= self.per_day:
            return "day"
        if self.per_minute:
            now = time.monotonic()
            self.tokens = min(self.per_minute, self.tokens + (now - self.last) * self.per_minute / 60)
            self.last = now
            if self.tokens < 1:
                return "minute"
            self.tokens -= 1
        self.count += 1
        return None


def _is_download(path: str) -> bool:
    return path == "/download"


class AccessGate:
    """운영자 토큰(Bearer 또는 ?token=)은 상한 없음. 공개 모드면 토큰 없는 /mcp 허용(상한·본문 크기 제한).
    틀린 토큰은 항상 401. 원격에서 토큰도 공개 설정도 없으면 503(fail closed). /health는 항상, /download는 링크가 곧 권한."""

    def __init__(self, app, token: str, public: bool, closed: bool = False,
                 limiter: PublicLimiter | None = None, public_max_body: int = 0):
        self.app, self.token, self.public, self.closed = app, token, public, closed
        self.limiter, self.public_max_body = limiter, public_max_body

    @staticmethod
    def _presented(scope) -> str:
        for k, v in scope.get("headers", []):
            if k == b"authorization":
                val = v.decode("latin-1")
                if val.lower().startswith("bearer "):
                    return val[7:].strip()
        for part in scope.get("query_string", b"").decode("latin-1").split("&"):
            name, _, value = part.partition("=")
            if name == "token":
                return value
        return ""

    @staticmethod
    def _body_size(scope) -> int:
        for k, v in scope.get("headers", []):
            if k == b"content-length":
                try:
                    return int(v)
                except ValueError:
                    return 0
        return 0

    async def _deny(self, scope, receive, send, status: int, msg: str, headers=None):
        await JSONResponse({"error": msg}, status_code=status, headers=headers)(scope, receive, send)

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or scope["path"] == "/health":
            await self.app(scope, receive, send)
            return
        got = self._presented(scope)
        owner = bool(self.token) and bool(got) and hmac.compare_digest(got.encode(), self.token.encode())
        if got and not owner:
            return await self._deny(scope, receive, send, 401, "unauthorized")
        if not owner and not _is_download(scope["path"]):
            if self.closed:
                return await self._deny(scope, receive, send, 503, "server access is not configured")
            if not self.public:
                return await self._deny(scope, receive, send, 401, "unauthorized")
            if self.public_max_body:
                too_big = f"공개 이용은 요청 크기 {self.public_max_body // 1024}KB까지입니다. 본문을 나눠 보내세요."
                if self._body_size(scope) > self.public_max_body:
                    return await self._deny(scope, receive, send, 413, too_big)
                body, more = bytearray(), True
                while more:
                    msg = await receive()
                    if msg["type"] != "http.request":
                        return
                    body.extend(msg.get("body", b""))
                    if len(body) > self.public_max_body:
                        return await self._deny(scope, receive, send, 413, too_big)
                    more = msg.get("more_body", False)
                replayed, upstream = False, receive

                async def receive(_body=bytes(body)):   # noqa: F811 — 읽은 본문을 내부 앱에 다시 넘긴다
                    nonlocal replayed
                    if not replayed:
                        replayed = True
                        return {"type": "http.request", "body": _body, "more_body": False}
                    return await upstream()
        if not owner and self.limiter and scope["method"] in ("POST", "GET") and \
                (scope["path"] == "/mcp" or _is_download(scope["path"])):
            reason = self.limiter.check()
            if reason == "minute":
                return await self._deny(scope, receive, send, 429, "요청이 많습니다. 1분 뒤 다시 시도하세요.",
                                        {"Retry-After": "60"})
            if reason == "day":
                return await self._deny(scope, receive, send, 429, "오늘 공개 이용 한도를 다 썼습니다. 내일 다시 이용하세요.",
                                        {"Retry-After": "3600"})
        await self.app(scope, receive, send)
