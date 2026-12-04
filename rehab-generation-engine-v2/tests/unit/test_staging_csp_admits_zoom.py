"""The staging web CSP admits the Zoom video the MDT page loads (spec 2026-09-24 §6)."""

import re
from pathlib import Path

CONF = Path(__file__).resolve().parents[2] / "deploy" / "hetzner" / "nginx" / "sites" / "20-staging.conf"


def _web_csp() -> dict:
    block = CONF.read_text(encoding="utf-8").split("server_name staging.uzcure.com;", 1)[1].split("server {", 1)[0]
    policy = re.search(r'set \$csp "([^"]+)"', block).group(1)
    return {d.split()[0]: d.split()[1:] for d in (p.strip() for p in policy.split(";")) if d}


def test_the_staging_web_csp_admits_zoom_video():
    csp = _web_csp()
    # zoom.us itself too: the toolkit calls https://zoom.us/wc/lsdk (Task 1's live check).
    assert {"https://zoom.us", "https://*.zoom.us", "wss://*.zoom.us"} <= set(csp["connect-src"])
    assert {"https://source.zoom.us", "blob:", "'wasm-unsafe-eval'"} <= set(csp["script-src"])
    assert "https://source.zoom.us" in csp["style-src"]
    assert "blob:" in csp["worker-src"]


def test_the_rest_of_the_staging_policy_is_unchanged():
    csp = _web_csp()
    assert csp["default-src"] == ["'self'"]
    assert csp["frame-ancestors"] == ["'none'"]
    assert csp["object-src"] == ["'none'"]
    assert "https://api-staging.uzcure.com" in csp["connect-src"]


SITES = Path(__file__).resolve().parents[2] / "deploy" / "hetzner" / "nginx" / "sites"
SNIPPET = SITES.parent / "snippets" / "web-static.conf"


def _permissions_policy(conf: str, server_name: str) -> str:
    """The Permissions-Policy a web site actually sends: the snippet's header, resolved."""
    header = re.search(r"add_header Permissions-Policy (\S+|\"[^\"]*\") always;", SNIPPET.read_text(encoding="utf-8")).group(1)
    if not header.startswith("$"):
        return header.strip('"')
    block = (SITES / conf).read_text(encoding="utf-8").split(f"server_name {server_name}", 1)[1].split("server {", 1)[0]
    return re.search(rf'set \{header} "([^"]*)"', block).group(1)


def test_staging_lets_the_page_use_camera_and_microphone_for_the_call():
    """Seen live 2026-09-24: "Permissions policy violation: camera is not allowed in this
    document" — the shared header disabled both, so no Zoom call could start."""
    policy = _permissions_policy("20-staging.conf", "staging.uzcure.com")
    assert "camera=(self)" in policy and "microphone=(self)" in policy


def test_production_keeps_camera_and_microphone_off():
    policy = _permissions_policy("10-prod.conf", "uzcure.com")
    assert policy == "camera=(), microphone=(), geolocation=(), payment=(), usb=()"
