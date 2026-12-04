"""Regression guard for CORS allow-origin handling.

A stale/narrow ``CORS_ALLOW_ORIGIN_REGEX`` env var once overrode the built-in
default and made the deployed backend reject the live SPA origin. The operator
regex therefore only ADDS origins to the built-in set.

Changed 2026-09-17 (backend-o6-prod-cors-loopback-credentials): these tests used
to pin that ``*.azurestaticapps.net`` and loopback origins were ALWAYS in the
built-in set. That was the defect -- production granted credentialed CORS to any
page on a user's machine and to any Azure Static Web App anyone can create. The
built-in set outside development/test is now the project's own domain; a
specific hosted frontend (e.g. the calm-grass SWA host) is allowed by listing it
exactly in CORS_ORIGINS. The additive-override guarantee is unchanged.
"""

import re

from app.core.cors import DEFAULT_CORS_ORIGIN_REGEX, build_allow_origin_regex

LIVE_FRONTEND = "https://uzcure.com"


def _matches(regex: str, origin: str) -> bool:
    return re.fullmatch(regex, origin) is not None


def test_default_allows_the_project_domain():
    assert _matches(DEFAULT_CORS_ORIGIN_REGEX, LIVE_FRONTEND)
    assert _matches(DEFAULT_CORS_ORIGIN_REGEX, "https://www.uzcure.com")


def test_unset_env_falls_back_to_default():
    for value in (None, "", "   "):
        assert _matches(build_allow_origin_regex(value), LIVE_FRONTEND)
        assert not _matches(build_allow_origin_regex(value), "https://evil.example")


def test_stale_narrow_env_override_still_allows_live_frontend():
    stale = r"^https://[a-z0-9-]+\.azurestaticapps\.net$"
    assert not _matches(stale, LIVE_FRONTEND)  # the override alone would reject it
    merged = build_allow_origin_regex(stale)
    assert _matches(merged, LIVE_FRONTEND)


def test_operator_regex_is_additive_not_replacing():
    merged = build_allow_origin_regex(r"^https://staging\.example\.com$")
    assert _matches(merged, "https://staging.example.com")  # operator origin added
    assert _matches(merged, LIVE_FRONTEND)  # default still honoured
    assert _matches(merged, "https://app.uzcure.com")  # default still honoured


def test_operator_regex_cannot_add_loopback_outside_development(monkeypatch):
    # S1: the declared class decides; the label passed (or not) decides nothing.
    monkeypatch.setenv("DEPLOYMENT_CLASS", "production")
    merged = build_allow_origin_regex(r"^http://localhost:\d+$", "development")
    assert not _matches(merged, "http://localhost:5173")
    monkeypatch.setenv("DEPLOYMENT_CLASS", "staging")
    assert not _matches(build_allow_origin_regex(r"^http://localhost:\d+$", "development"), "http://localhost:5173")
    monkeypatch.setenv("DEPLOYMENT_CLASS", "local")
    assert _matches(build_allow_origin_regex(None, "production"), "http://localhost:5173")
