"""Vercel 진입점(루트 app.py). 엔드포인트: /mcp(Streamable HTTP), /health, /download.

필수 환경변수: MCP_ACCESS_TOKEN(본인만 사용) — 없으면 /mcp는 503으로 닫힌다. 공개 전환은 MCP_PUBLIC_ACCESS=1.
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "src"))

from rfp_detail_mcp.server import http_app  # noqa: E402

app = http_app()
