"""Each web site's CSP admits its own API origin for requests AND media.

The web client streams a protected plan demonstration with a media element
from the API origin (frontend lib/media-playback.ts: apiUrl(playback_path);
engine media_routes.py /media/playback/{handle}). Production sent
``media-src 'self' blob: https://myrehabvideos.blob.core.windows.net`` while the
web app is uzcure.com and the API api.uzcure.com (read-only from the live
edge, 2026-10-08), so every playback was blocked in production; preview sent
no CSP and could not see it. The frontend's single policy source
(apps/web/scripts/content-security-policy.mjs) puts the API origin in both
directives; these edge copies must agree.
"""

import re
from pathlib import Path

import pytest

SITES = Path(__file__).resolve().parents[2] / "deploy" / "hetzner" / "nginx" / "sites"

# (site file, web server_name, the API server_name of the same environment)
# Owner authorized the production change 2026-10-09: 10-prod.conf admits
# https://api.uzcure.com in media-src (applied to the live edge separately).
WEB_SITES = [
    ("10-prod.conf", "uzcure.com", "api.uzcure.com"),
    ("20-staging.conf", "staging.uzcure.com", "api-staging.uzcure.com"),
]
MEDIA_SITES = [
    ("10-prod.conf", "uzcure.com", "api.uzcure.com"),
    ("20-staging.conf", "staging.uzcure.com", "api-staging.uzcure.com"),
]


def _block(conf: str, server_name: str) -> str:
    text = (SITES / conf).read_text()
    return text.split(f"server_name {server_name}", 1)[1].split("server {", 1)[0]


def _csp(conf: str, server_name: str) -> dict:
    policy = re.search(r'set \$csp "([^"]+)"', _block(conf, server_name)).group(1)
    return {d.split()[0]: d.split()[1:] for d in (p.strip() for p in policy.split(";")) if d}


@pytest.mark.parametrize("conf,web,api", WEB_SITES)
def test_the_api_of_the_same_environment_exists_in_the_file(conf, web, api):
    assert re.search(rf"server_name {re.escape(api)};", (SITES / conf).read_text()), (conf, api)


@pytest.mark.parametrize("conf,web,api", MEDIA_SITES)
def test_the_web_csp_admits_its_api_for_requests_and_media(conf, web, api):
    csp = _csp(conf, web)
    assert f"https://{api}" in csp["connect-src"], (conf, csp["connect-src"])
    assert f"https://{api}" in csp["media-src"], (conf, csp["media-src"])


@pytest.mark.parametrize("conf,web,api", WEB_SITES)
def test_media_src_keeps_native_same_origin_and_object_sources(conf, web, api):
    assert {"'self'", "blob:"} <= set(_csp(conf, web)["media-src"])


def test_staging_retires_the_external_blob_origin():
    csp = _csp("20-staging.conf", "staging.uzcure.com")
    assert not any("blob.core.windows.net" in source for name in ("img-src", "media-src") for source in csp[name])


def test_the_staging_site_file_closes_the_anonymous_exercise_video_alias():
    """V-SEC (2026-10-11): the staging edge served every file under /media/exercise-videos/ to an
    anonymous request (206 video/mp4, no login). The location stays declared, so a later sync
    cannot silently reopen it, and answers 404; videos reach a doctor or patient only through
    the API's authenticated media routes. Production's site file is unchanged."""
    import re

    text = (SITES / "20-staging.conf").read_text(encoding="utf-8")
    block = re.search(r"location \^~ /media/exercise-videos/ \{(.*?)\}", text, re.S)
    assert block, "the staging site must keep the closed location"
    assert block.group(1).split("#")[0].strip() == "return 404;", block.group(1)
    assert "alias /srv/web/media/exercise-videos/;" not in text


API_ORIGINS = {"https://api.uzcure.com", "https://api-staging.uzcure.com"}


@pytest.mark.parametrize("conf,web,api", WEB_SITES)
def test_media_src_admits_exactly_its_own_api_origin(conf, web, api):
    media_apis = {s for s in _csp(conf, web)["media-src"] if s in API_ORIGINS or "api" in s}
    assert media_apis == {f"https://{api}"}, (conf, media_apis)
