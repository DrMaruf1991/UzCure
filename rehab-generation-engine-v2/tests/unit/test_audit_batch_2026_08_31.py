"""Regressions for the audit findings fixed in one batch on 2026-08-31.

Each was REPRODUCED against the live deployed system before any code changed;
the evidence is recorded per test. Findings the audit asserted but production
disproved are recorded here too, so a future edit cannot "fix" a non-defect.
"""

from __future__ import annotations

import inspect


# ── C-6: the catalogue must be able to say "no demonstration is wanted" ───────
# Reproduced against production: verified 1014 · placeholder 958 ·
# unavailable 489, and NO CHECK constraint on video_status. Breathing
# education, activity pacing, energy conservation and ADL advice were stored as
# `unavailable`, which reads as missing — three audits reported the resulting
# non-defect, one of them inverted.

def test_not_required_is_a_first_class_video_status() -> None:
    from app.models.exercise_library import (
        VIDEO_STATUS_NOT_REQUIRED,
        VIDEO_STATUS_VOCABULARY,
    )

    assert VIDEO_STATUS_NOT_REQUIRED in VIDEO_STATUS_VOCABULARY
    assert VIDEO_STATUS_VOCABULARY == {
        "verified",
        "placeholder",
        "unavailable",
        "not_required",
        "pending_review",
    }


def test_a_deliberate_absence_is_not_a_coverage_gap() -> None:
    """The whole point: `not_required` must never be counted as missing media."""
    from app.models.exercise_library import video_is_a_gap

    assert video_is_a_gap("not_required") is False
    assert video_is_a_gap("placeholder") is True
    assert video_is_a_gap("unavailable") is True
    assert video_is_a_gap("verified") is False
    assert video_is_a_gap(None) is False


def test_introducing_not_required_serves_no_video_and_breaks_nothing() -> None:
    """Backward compatibility: every consumer gates on == 'verified'."""
    from app.models.exercise_library import _playable_video_url

    url = "https://example.invalid/clip.mp4"
    assert _playable_video_url(url, "verified") is not None
    for status in ("placeholder", "unavailable", "not_required", None):
        assert _playable_video_url(url, status) is None, status


# ── L-14: the product ships four languages ───────────────────────────────────
# Reproduced: public_landing_data.py reported supported_languages=3 while all
# 2,461 registry exercises carry four authored names (9844/9844 verified
# against production) and four languages are a generation release gate.

def test_the_public_page_reports_four_languages() -> None:
    from app.api.endpoints import public_landing_data

    source = inspect.getsource(public_landing_data)
    assert "supported_languages=4," in source
    assert "supported_languages=3," not in source


# ── M-9: a destructive script must know which deployment it targets ──────────
# Reproduced: purge_patients, cleanup_duplicate_current_plans,
# cleanup_incomplete_journal_feed and cleanup_legacy_notification_spam contain
# ZERO references to ENVIRONMENT. They are not unguarded — each defaults to a
# dry run and commits only on --apply — but nothing stopped --apply from
# committing against the production clinical database.

def test_a_dry_run_is_always_permitted() -> None:
    from app.core.destructive_guard import guard_destructive_apply

    guard_destructive_apply(apply=False, script_name="t")  # must not raise


def test_committing_against_production_is_refused(monkeypatch) -> None:
    import app.core.destructive_guard as guard

    monkeypatch.setattr(guard, "current_environment", lambda: "production")
    try:
        guard.guard_destructive_apply(apply=True, script_name="purge_patients")
    except guard.ProductionDestructiveOperationRefused as exc:
        assert "refusing to COMMIT" in str(exc)
        assert guard.PRODUCTION_OVERRIDE_FLAG in str(exc)
    else:
        raise AssertionError("a committing production run must be refused")


def test_explicit_override_is_honoured(monkeypatch) -> None:
    """Refusal must be overridable, or the guard gets deleted the first time
    someone genuinely needs it."""
    import app.core.destructive_guard as guard

    monkeypatch.setattr(guard, "current_environment", lambda: "production")
    guard.guard_destructive_apply(
        apply=True, script_name="purge_patients", override=True
    )


def test_other_deployments_are_unaffected(monkeypatch) -> None:
    import app.core.destructive_guard as guard

    for environment in ("staging", "development", "test", ""):
        monkeypatch.setattr(guard, "current_environment", lambda e=environment: e)
        guard.guard_destructive_apply(apply=True, script_name="t")


def test_purge_patients_consults_the_guard() -> None:
    from app.scripts import purge_patients

    source = inspect.getsource(purge_patients)
    assert "guard_destructive_apply(" in source
    assert "ProductionDestructiveOperationRefused" in source


# ── M-8, re-measured 2026-10-11 (S9c): exercise_linker had no importer left ──
# The 2026-08-31 test kept it because app/api/endpoints/constraints.py imported
# link_plan_exercises. On the assembled release (engine 8338e48 + host f05febb3)
# no module outside the deleted registry package imports it; it is deleted with
# the Python registry it linked against.

def test_the_legacy_linker_and_its_registry_are_gone() -> None:
    from pathlib import Path

    services = Path(__file__).resolve().parents[2] / "app" / "services"
    for name in ("exercise_linker.py", "registry_compat.py", "registry_index.py", "video_registry.py",
                 "ai_exercise_constraint.py"):
        assert not (services / name).exists(), name
    # A leftover __pycache__ directory is not code; no Python source may remain.
    assert not list((services / "registries").rglob("*.py"))


# ── H-14: a delivered plan's clinical content must be bounded ────────────────
# Reproduced: only `phases` carried a maximum (8). medication_schedule,
# drug_interactions and safety_alerts (and three sections retired on
# 2026-10-01) had NO upper bound, and Phase.exercises had only a minimum.
# Bounds are set 4-8x above the maxima observed across 57 delivered production
# plans (safety_alerts 10, medication_schedule 5, exercises/phase 5, phases 2),
# so they cannot reject a clinically real plan.

def test_every_clinical_list_on_a_delivered_plan_is_bounded() -> None:
    from annotated_types import MaxLen

    from app.features.plan_generation.domain.entities import GeneratedPlan, Phase

    def max_len(model, field):
        info = model.model_fields[field]
        for m in info.metadata or []:
            if isinstance(m, MaxLen):
                return m.max_length
        return None

    for field in (
        "phases",
        "medication_schedule",
        "drug_interactions",
        "safety_alerts",
    ):
        assert max_len(GeneratedPlan, field) is not None, f"{field} is unbounded"

    assert max_len(Phase, "exercises") is not None, "exercises per phase is unbounded"


def test_the_bounds_are_far_above_real_clinical_output() -> None:
    """A bound that rejects a legitimate plan is a clinical harm, not a fix."""
    from annotated_types import MaxLen

    from app.features.plan_generation.domain.entities import GeneratedPlan, Phase

    def max_len(model, field):
        return next(
            m.max_length
            for m in model.model_fields[field].metadata
            if isinstance(m, MaxLen)
        )

    observed = {  # measured over 57 delivered production plans
        "safety_alerts": 10,
        "medication_schedule": 5,
        "phases": 2,
    }
    for field, seen in observed.items():
        assert max_len(GeneratedPlan, field) >= seen * 3, field
    assert max_len(Phase, "exercises") >= 5 * 3


# ── R-0b: a self-reported failure must reach somebody ────────────────────────
# Reproduced: _self_check set ok=False and wrote a log warning, and stopped.
# A plan could be DELIVERED while declaring itself non-compliant with nothing
# on the doctor's screen saying so.

def test_a_failed_self_check_becomes_a_doctor_visible_escalation() -> None:
    from app.features.plan_generation.jobs import worker

    source = inspect.getsource(worker)
    assert '"code": "plan_self_check_failed",' in source
    assert 'result["__meta"]["escalation_reasons"] = _reasons' in source


def test_a_failed_self_check_does_not_discard_the_plan() -> None:
    """The violations are self-reporting defects, not proof the plan is wrong.

    Failing closed here would trade a silent failure for a louder one and cost
    the patient a usable plan.
    """
    from app.features.plan_generation.jobs import worker

    source = inspect.getsource(worker)
    marker = 'if not _check.get("ok"):'
    start = source.find(marker)
    assert start != -1
    block = source[start : start + 700]
    assert "raise" not in block


# ── M-11: a test runner must not ship inside the clinical runtime image ──────
# Reproduced: requirements.txt declared pytest==9.0.3 and pytest-asyncio==1.3.0,
# so both were installed into the deployed image; no lock file existed, leaving
# production's installed set undeterminable.

def test_no_test_framework_in_the_runtime_requirements() -> None:
    import pathlib

    runtime = pathlib.Path("requirements.txt").read_text(encoding="utf-8").lower()
    for package in ("pytest", "hypothesis"):
        assert not any(
            line.strip().startswith(package)
            for line in runtime.splitlines()
        ), package


def test_test_dependencies_are_declared_somewhere() -> None:
    """Removing them from runtime must not lose them entirely."""
    import pathlib

    dev = pathlib.Path("requirements-dev.txt")
    assert dev.exists(), "requirements-dev.txt is missing"
    body = dev.read_text(encoding="utf-8").lower()
    assert "pytest" in body


def test_the_deployed_installed_set_is_recorded() -> None:
    """Captured with pip freeze INSIDE the image, not resolved on a laptop."""
    import pathlib

    lock = pathlib.Path("requirements.lock")
    assert lock.exists(), "requirements.lock is missing"
    packages = [
        line
        for line in lock.read_text(encoding="utf-8").splitlines()
        if line.strip() and not line.startswith("#")
    ]
    assert len(packages) > 50, len(packages)


# ── L-15/16: the API must not permit inline script or name its server ────────
# Reproduced against production: `Server: uvicorn`, and CSP carrying
# 'unsafe-inline' for script-src and style-src on every response — while /docs,
# /redoc and /openapi.json all return 404, so nothing renders HTML at all.

def test_non_docs_responses_forbid_inline_script_and_style() -> None:
    """Assert on the two CSP strings themselves, not on where `else:` falls."""
    import re

    from app.middleware import security_headers

    source = inspect.getsource(security_headers.SecurityHeadersMiddleware)
    # Rebuild each concatenated policy literal.
    blocks = re.findall(
        r'Content-Security-Policy"\] = \(\s*((?:"[^"]*"\s*)+)\)', source
    )
    assert len(blocks) == 2, f"expected a docs policy and an API policy, got {len(blocks)}"
    docs_policy, api_policy = blocks
    assert "unsafe-inline" in docs_policy, "Swagger UI genuinely needs it"
    assert "unsafe-inline" not in api_policy, "the JSON API must not permit it"


def test_the_server_implementation_is_not_advertised() -> None:
    """The Server header must be overwritten with a name that reveals nothing."""
    import re

    from app.middleware import security_headers

    source = inspect.getsource(security_headers.SecurityHeadersMiddleware)
    match = re.search(r'response\.headers\["Server"\]\s*=\s*"([^"]+)"', source)
    assert match, "the Server header is not overwritten"
    assert "uvicorn" not in match.group(1).lower()
    assert "starlette" not in match.group(1).lower()
