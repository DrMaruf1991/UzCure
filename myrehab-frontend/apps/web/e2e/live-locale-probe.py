"""Failing-first live probe for two defects. Run against any base URL.

Usage: python live-locale-probe.py <base_url>   (no default; default-deny network barrier)

ASSERTIONS
  A. Uzbek Cyrillic orthography: no mid-word `э` after a consonant in rendered
     uz-Cyrl chrome. Uzbek Cyrillic uses `э` word-initially only.
  B. Uzbek script consistency: uz-Latn and uz-Cyrl must use the same term for
     the same nav key (Kuzatuv <-> Кузатув, not Мониторинг).
  C. Landing catalogue is fetched exactly once per page load.

Exit code 0 = all assertions hold. 1 = at least one reproduced failure.
Read-only: GET navigation plus a read-only workspace demo session.
"""
import io
import re
import sys

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8")
# Network barrier, default-deny (same policy as scripts/lib/production-barrier.mjs):
# no default target; only loopback or a host in UZCURE_NETWORK_ALLOW, or the live
# site BY NAME under an integrator-named UZCURE_LIVE_READ=1 run. Raw IPs other
# than loopback are always refused. This probe opens a workspace session.
import ipaddress
import os
from urllib.parse import urlparse
if len(sys.argv) < 2:
    sys.exit("usage: python live-locale-probe.py <base_url>  (e.g. http://127.0.0.1:3205)")
BASE = sys.argv[1].rstrip("/")
_host = (urlparse(BASE).hostname or "").lower().rstrip(".")
_allow = {h.strip().lower() for h in os.environ.get("UZCURE_NETWORK_ALLOW", "").split(",") if h.strip()}
def _allowed(host):
    try:
        ip = ipaddress.ip_address(host)
        mapped = getattr(ip, "ipv4_mapped", None)
        return ip.is_loopback or (mapped is not None and mapped.is_loopback) or host in _allow
    except ValueError:
        live = ".".join(["uzcure", "com"])
        if host == "localhost" or host.endswith(".localhost") or host in _allow:
            return True
        return os.environ.get("UZCURE_LIVE_READ") == "1" and (host == live or host.endswith("." + live))
if not _allowed(_host):
    sys.exit(f"UzCure network barrier (default-deny): target {_host} refused. Use the local stack, UZCURE_NETWORK_ALLOW, or UZCURE_LIVE_READ=1 for an integrator-named probe by name.")

from playwright.sync_api import sync_playwright  # noqa: E402  (after the barrier)

CONSONANTS = "бвгджзйклмнпрстфхцчшщқғҳ"
BAD_E = re.compile(f"[{CONSONANTS}{CONSONANTS.upper()}]э")
BAD_TS = re.compile(r"тси(я|о)")

failures = []
notes = []

with sync_playwright() as p:
    browser = p.chromium.launch(channel="chrome", headless=False)
    ctx = browser.new_context(viewport={"width": 1440, "height": 1000})
    page = ctx.new_page()

    # ---- C: landing catalogue request count ----
    calls = []
    page.on("request", lambda r: calls.append(r.url) if "landing-data" in r.url else None)
    page.goto(f"{BASE}/", wait_until="domcontentloaded", timeout=45000)
    page.wait_for_timeout(4000)
    if len(calls) != 1:
        failures.append(f"C. landing-data requested {len(calls)}x per load (expected exactly 1)")
    else:
        notes.append("C. landing-data requested exactly once")

    # ---- A/B: uz-Cyrl rendered chrome ----
    page.goto(f"{BASE}/login", wait_until="domcontentloaded", timeout=45000)
    page.wait_for_timeout(1500)
    btn = page.get_by_role("button", name="Doctor", exact=True)
    if btn.count() == 0:
        failures.append("setup: Doctor role button not present on /login")
    else:
        btn.first.click()
        page.wait_for_timeout(5000)
        if not page.url.startswith(f"{BASE}/dashboard"):
            failures.append(f"setup: did not reach dashboard (at {page.url})")
        else:
            texts = {}
            for lang in ("uz", "uz-Cyrl"):
                page.evaluate("(l)=>localStorage.setItem('myrehab_lang',l)", lang)
                page.reload(wait_until="domcontentloaded")
                page.wait_for_timeout(3000)
                texts[lang] = page.inner_text("body")

            cyr = texts["uz-Cyrl"]
            bad = sorted({m.group(0) for m in BAD_E.finditer(cyr)})
            if bad:
                words = sorted(
                    {w for w in re.findall(r"[А-Яа-яЎўҚқҒғҲҳЁё]+", cyr) if BAD_E.search(w)}
                )
                failures.append(
                    f"A. uz-Cyrl mid-word 'э' after consonant in rendered chrome: {words[:8]}"
                )
            else:
                notes.append("A. no mid-word 'э' in rendered uz-Cyrl chrome")

            if BAD_TS.search(cyr):
                words = sorted({w for w in re.findall(r"[А-Яа-яЁё]+", cyr) if BAD_TS.search(w)})
                failures.append(f"A2. uz-Cyrl 'тси' where 'ци' is correct: {words[:6]}")

            lat = texts["uz"]
            pairs = [("Kuzatuv", "Кузатув", "monitoring"), ("Klinik nazorat", "Клиник назорат", "audit")]
            for latin, cyrillic, key in pairs:
                if latin in lat and cyrillic not in cyr:
                    failures.append(
                        f"B. uz-Latn shows {latin!r} for {key} but uz-Cyrl does not show {cyrillic!r}"
                    )
                elif latin in lat:
                    notes.append(f"B. {key}: {latin} <-> {cyrillic} consistent")

            # Brand names must stay English in Cyrillic.
            for brand in ("MyHub", "MDT"):
                if brand not in cyr:
                    failures.append(f"D. product name {brand!r} missing/translated in uz-Cyrl chrome")
                else:
                    notes.append(f"D. {brand} preserved in uz-Cyrl")

    browser.close()

print(f"=== live probe against {BASE} ===")
for n in notes:
    print(f"  PASS  {n}")
for f in failures:
    print(f"  FAIL  {f}")
print(f"\n{len(notes)} passed, {len(failures)} failed")
sys.exit(1 if failures else 0)
