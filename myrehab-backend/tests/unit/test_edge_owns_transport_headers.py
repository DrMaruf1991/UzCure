"""One owner per transport header on the proxied API (external audit 2026-10-10).

Root: the app's SecurityHeadersMiddleware and the nginx api-proxy snippet both
set Strict-Transport-Security (31536000 vs 63072000) and X-Content-Type-Options,
so api-staging returned each twice with conflicting HSTS values. Invariant:
every header the edge snippet adds that the app also emits is hidden from the
upstream response with proxy_hide_header, so exactly one copy reaches clients.

Scope (ROOT 2, 2026-10-10): the hide lives in a STAGING-ONLY snippet
(api-proxy-staging.conf) included solely by the api-staging server block. The
shared snippet is also included by the production API blocks, so it stays
byte-for-byte at its pre-change content until staging proves the change.
"""

import re
from pathlib import Path

from starlette.applications import Starlette
from starlette.responses import PlainTextResponse
from starlette.routing import Route
from starlette.testclient import TestClient

from app.middleware.security_headers import SecurityHeadersMiddleware

_NGINX = Path(__file__).resolve().parents[2] / "deploy/hetzner/nginx"
_SNIPPET = _NGINX / "snippets/api-proxy-staging.conf"
_SHARED = _NGINX / "snippets/api-proxy.conf"


def _app_header_names() -> set[str]:
    app = Starlette(routes=[Route("/x", lambda r: PlainTextResponse("ok"))])
    app.add_middleware(SecurityHeadersMiddleware)
    return {k.lower() for k in TestClient(app).get("/x").headers.keys()}


def test_every_edge_header_the_app_also_sets_is_hidden_from_upstream():
    text = _SNIPPET.read_text(encoding="utf-8")
    added = {m.lower() for m in re.findall(r"^\s*add_header\s+(\S+)", text, re.M)}
    hidden = {m.lower() for m in re.findall(r"^\s*proxy_hide_header\s+(\S+?);", text, re.M)}
    overlap = added & _app_header_names()
    assert {"strict-transport-security", "x-content-type-options"} <= overlap
    assert overlap <= hidden, f"duplicated at the edge: {sorted(overlap - hidden)}"


def _server_blocks(conf: str) -> dict[str, str]:
    blocks = {}
    for block in re.split(r"^server\s*\{", conf, flags=re.M)[1:]:
        name = re.search(r"server_name\s+([^;]+);", block)
        if name:
            blocks[name.group(1).strip()] = block
    return blocks


def test_only_the_staging_api_block_includes_the_staging_snippet():
    staging = _server_blocks((_NGINX / "sites/20-staging.conf").read_text(encoding="utf-8"))
    assert "snippets/api-proxy-staging.conf" in staging["api-staging.uzcure.com"]
    others = [n for n, b in staging.items() if "api-proxy-staging.conf" in b]
    assert others == ["api-staging.uzcure.com"]
    prod = (_NGINX / "sites/10-prod.conf").read_text(encoding="utf-8")
    assert "api-proxy-staging.conf" not in prod
    assert "snippets/api-proxy.conf" in prod


def test_the_shared_production_snippet_is_unchanged():
    text = _SHARED.read_text(encoding="utf-8")
    assert "proxy_hide_header" not in text
    assert 'add_header Strict-Transport-Security "max-age=63072000" always;' in text
    assert 'add_header X-Content-Type-Options "nosniff" always;' in text
    # Staging snippet = shared snippet + the two hides (and comments) only.
    def body(t: str) -> list[str]:
        return [l.strip() for l in t.splitlines() if l.strip() and not l.strip().startswith("#")]
    staging = [l for l in body(_SNIPPET.read_text(encoding="utf-8")) if not l.startswith("proxy_hide_header")]
    assert staging == body(text)
