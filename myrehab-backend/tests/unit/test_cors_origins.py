from app.core.cors import parse_cors_origins


def test_parse_cors_origins_normalizes_trailing_slashes_and_case():
    raw = "https://APP.uzcure.com/, https://www.uzcure.com/"

    origins = parse_cors_origins(raw)

    assert origins == ["https://app.uzcure.com", "https://www.uzcure.com"]


def test_parse_cors_origins_drops_paths_queries_and_duplicates():
    raw = "https://app.uzcure.com/dashboard?x=1,https://app.uzcure.com/,http://localhost:5173/"

    origins = parse_cors_origins(raw)

    assert origins == ["https://app.uzcure.com", "http://localhost:5173"]


def test_parse_cors_origins_skips_invalid_entries():
    raw = "app.uzcure.com, ,not-a-url,http://127.0.0.1:5173"

    origins = parse_cors_origins(raw)

    assert origins == ["http://127.0.0.1:5173"]


# ── Default allow-origin regex (Fix C: Azure SWA safety net) ──

import re

from app.core.cors import DEFAULT_CORS_ORIGIN_REGEX


def _regex_allows(origin: str) -> bool:
    return bool(re.match(DEFAULT_CORS_ORIGIN_REGEX, origin))


# Changed 2026-09-17 (backend-o6-prod-cors-loopback-credentials): the default
# used to allow every *.azurestaticapps.net host, myrehab-frontend*.onrender.com
# and loopback on any port in every environment. Those are hosts anyone can
# register (or any page on a user's own machine), so production granted them a
# credentialed session. The deployed default is the project's own domain; hosted
# frontends are listed exactly in CORS_ORIGINS, and loopback is development/test
# only (tests/unit/test_cors_environment_scope.py).
def test_default_regex_does_not_trust_shared_hosting_or_loopback():
    assert not _regex_allows("https://calm-grass-0649ed610.7.azurestaticapps.net")
    assert not _regex_allows("https://myrehab-frontend-rhvw.onrender.com")
    assert not _regex_allows("http://localhost:5173")
    assert not _regex_allows("http://127.0.0.1:3000")


def test_default_regex_allows_uzcure():
    assert _regex_allows("https://app.uzcure.com")
    assert _regex_allows("https://uzcure.com")
    assert _regex_allows("https://www.uzcure.com")


def test_default_regex_rejects_spoofs_and_non_tls():
    assert not _regex_allows("https://azurestaticapps.net")
    assert not _regex_allows("https://calm.azurestaticapps.net.evil.com")
    assert not _regex_allows("http://calm-grass.7.azurestaticapps.net")
    assert not _regex_allows("https://evil.com")
    assert not _regex_allows("https://uzcure.com.evil.com")
    # The retired myrehab.uz domain must NOT be a trusted credentialed origin.
    # It serves nothing (404, and videos/cdn have no DNS at all) and we no longer
    # control what it points at, so keeping it allow-listed would be a takeover risk.
    assert not _regex_allows("https://myrehab.uz")
    assert not _regex_allows("https://app.myrehab.uz")
    # onrender: only the myrehab-frontend service, TLS only, no spoof suffixes
    assert not _regex_allows("https://evil.onrender.com")
    assert not _regex_allows("https://myrehab-backend.onrender.com")
    assert not _regex_allows("http://myrehab-frontend-rhvw.onrender.com")
    assert not _regex_allows("https://myrehab-frontend.onrender.com.evil.com")


def test_settings_default_origin_regex_matches_production_not_retired_domain():
    """The Settings default must name uzcure.com and must not name myrehab.uz.

    app/core/cors.py has its own DEFAULT_CORS_ORIGIN_REGEX, which the tests above
    cover. app/core/config.py declares a SECOND default, on the
    CORS_ALLOW_ORIGIN_REGEX field, and it used to name the retired myrehab.uz
    domain while omitting uzcure.com entirely -- the exact origin the test above
    calls a takeover risk.

    It granted nothing, because main.py reads the CORS_ALLOW_ORIGIN_REGEX
    environment variable directly rather than this field, and a live preflight
    from https://myrehab.uz is rejected with 400. That is precisely why it
    survived: no test looked at it. This one does, so the two defaults cannot
    drift apart again.
    """
    import re

    from app.core.config import Settings

    pattern = Settings.model_fields["CORS_ALLOW_ORIGIN_REGEX"].default

    assert re.match(pattern, "https://uzcure.com")
    assert re.match(pattern, "https://app.uzcure.com")
    assert re.match(pattern, "https://www.uzcure.com")

    assert not re.match(pattern, "https://myrehab.uz")
    assert not re.match(pattern, "https://app.myrehab.uz")
    assert not re.match(pattern, "https://uzcure.com.evil.com")
