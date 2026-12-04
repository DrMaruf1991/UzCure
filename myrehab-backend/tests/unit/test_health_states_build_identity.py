"""The running process must state which build it is, on every probe.

Root of a whole class of false attestations: until 2026-09-01 nothing served by
the API reported its own build. Deployment claims were inferred from
`az webapp config`, which is precisely what drifts — and it did: the execution
ledger attested 3dca73c while the production slot was serving image 7106821, so
an entire four-language acceptance run was labelled with a build that was never
running. An attestation that cannot be checked against the running process is
not evidence.

This pins the contract so that regression is impossible: /health names the
build, without reopening L-01 (no exploitable dependency version).
"""

from __future__ import annotations

import app.main as main


def _health(monkeypatch, *, sha: str, db_ok: bool = True):
    import app.api.endpoints.health as health_mod

    monkeypatch.setattr(health_mod, "_probe_authorized", lambda _h: False)

    def _db():
        if not db_ok:
            raise RuntimeError("db down")

    monkeypatch.setattr(health_mod, "_check_db", _db)

    class _S:
        GIT_COMMIT_SHA = sha

    import app.core.config as cfg

    monkeypatch.setattr(cfg, "get_settings", lambda: _S())
    return main.health(request=None, x_internal_probe=None)


def test_healthy_response_names_the_build(monkeypatch):
    body = _health(monkeypatch, sha="05655f8abc")
    assert body["status"] == "ok"
    assert body["build"] == "05655f8abc", (
        "an anonymous probe must be able to identify the running build; "
        "without it no deployment attestation is verifiable"
    )


def test_unhealthy_response_still_names_the_build(monkeypatch):
    # The build matters MOST when the deployment is broken: "which build is
    # failing?" is unanswerable if only healthy responses carry identity.
    resp = _health(monkeypatch, sha="05655f8abc", db_ok=False)
    assert resp.status_code == 503
    import json

    assert json.loads(resp.body)["build"] == "05655f8abc"


def test_missing_sha_is_reported_as_unknown_never_omitted(monkeypatch):
    # An absent build arg must be loudly "unknown", not a missing key that a
    # harness would read as "field not supported by this old build".
    assert _health(monkeypatch, sha="")["build"] == "unknown"


def test_exploitable_version_string_is_not_exposed_anonymously(monkeypatch):
    """L-01 stays closed: a git SHA is opaque, a dependency version is not."""
    body = _health(monkeypatch, sha="05655f8abc")
    assert "version" not in body
    assert set(body) == {"status", "service", "build"}
