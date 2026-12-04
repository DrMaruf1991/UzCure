"""The reviewing physician's decisions, as executable contract tests.

Dr. Salokhiddinov reviewed the draft bundle on 2026-09-15, declined to sign it,
and set the policy architecture (`docs/clinical/2026-09-12-policy-bundle-signoff.md`
§6). His point 10 asks for exactly this file: a future code or policy change
that reintroduces a global evidence HOLD, a hardcoded clinical pathway, or
universal required-fact blocking must fail the build rather than be discovered
in a generated plan.

Two halves. The first reads the bundle that will actually be signed and shipped
and asserts the decisions are still in it. The second runs the real engine over
that same bundle, because a decision that is only true of the JSON is not a
behaviour — the empty `acute_danger_taxonomy`, in particular, is not an absence
but the dynamic mode, and the test that matters is that an acute finding still
HOLDs while an ordinary case still PROCEEDs.

Guards fail loudly by design. If one of these fails because the policy genuinely
changed, that change needs the physician's signature, not an edited assertion.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from app.features.plan_generation.policy.bundle import bundle_from_payload
from app.features.plan_generation.policy.engine import evaluate

BUNDLE_PATH = (
    Path(__file__).resolve().parents[3]
    / "policy_bundles"
    / "uzcure-rehab-policy-2026-09-05-draft.json"
)

# Providers approved AND enabled for production. Decision 7: a provider is not
# authorised because it appears in a draft, and adding one is a policy revision
# with a new signature — never a quiet edit to this tuple.
APPROVED_PROVIDERS = ("openai",)


@pytest.fixture(scope="module")
def payload() -> dict:
    return json.loads(BUNDLE_PATH.read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def bundle(payload: dict):
    return bundle_from_payload(payload)


def _run(bundle, **kwargs):
    return evaluate(bundle, provider="openai", **kwargs)


# ── what the bundle says ───────────────────────────────────────────────────


def test_no_hardcoded_acute_danger_taxonomy(payload: dict):
    """Decision 1. Acute danger is recognised per patient, not from a list.

    The first call coins a rule id from the case in front of it, so every acute
    finding grades as UNKNOWN_RULE_ID and holds. A fixed taxonomy would be the
    hardcoded clinical pathway the physician declined to introduce.
    """
    assert payload["acute_danger_taxonomy"] == [], (
        "an acute-danger taxonomy was added to the bundle; the physician declined "
        "to introduce one without a named regulatory or safety requirement that a "
        "deterministic rule is mandatory"
    )


def test_no_universal_required_fact_blocking(payload: dict):
    """Decision 2. `required_patient_facts` can only express ONE list applied to
    every patient, and a universal list blocks rehabilitation for patients who
    never needed that fact. What is materially necessary is decided per case."""
    assert payload["required_patient_facts"] == [], (
        "a universal required-fact list was added; it would block every patient "
        "missing that fact, whether or not the fact matters for them"
    )


def test_evidence_uncertainty_does_not_hold_globally(payload: dict):
    """Decision 3. Generate and flag for doctor review, not a global HOLD."""
    assert payload["acute_disposition_rules"]["EVIDENCE_NOT_VERIFIED"] != "HOLD", (
        "EVIDENCE_NOT_VERIFIED is back to HOLD: ordinary isolated evidence "
        "uncertainty would again stop generation instead of being flagged"
    )


@pytest.mark.parametrize(
    ("rule", "disposition"),
    [
        ("UNKNOWN_RULE_ID", "HOLD"),
        ("REQUIRED_FACT_MISSING", "HOLD"),
        ("REGISTRY_ID_INVALID", "HOLD"),
        ("PRIVACY_FIELD_NOT_ALLOWED", "BLOCK"),
    ],
)
def test_the_deterministic_safeguards_stay(payload: dict, rule: str, disposition: str):
    """Decision 8. Relaxing evidence must not relax the engineering controls."""
    assert payload["acute_disposition_rules"][rule] == disposition


def test_only_approved_providers_may_receive_patient_context(payload: dict):
    """Decision 7, and the covering letter: authorize only the provider actually
    enabled and approved for production."""
    providers = tuple(row["provider"] for row in payload["provider_privacy_policies"])
    assert providers == APPROVED_PROVIDERS


def test_no_provider_may_receive_direct_identifiers(payload: dict):
    for row in payload["provider_privacy_policies"]:
        assert row.get("allow_direct_identifiers") is False, row["provider"]
        assert "DIRECT_IDENTIFIER" not in row["allowed_classifications"], row["provider"]


def test_all_four_languages_are_generated_directly(payload: dict):
    """Decision 6. Direct target-language generation, no translation call."""
    assert payload["language_requirements"]["supported"] == ["en", "ru", "uz", "uz-Cyrl"]


# ── what the bundle DOES ───────────────────────────────────────────────────


@pytest.mark.parametrize("state", ["PRESENT", "UNCERTAIN", "CONTRADICTED"])
def test_an_acute_finding_holds_whatever_rule_id_the_model_coined(bundle, state: str):
    """Decision 1, as behaviour. The id is invented per patient and is therefore
    never in the taxonomy — which is exactly why it holds."""
    result = _run(
        bundle,
        acute_findings=({"rule_id": "unstable_cardiac_decompensation", "state": state},),
    )
    assert result.disposition == "HOLD"


def test_an_acute_finding_the_case_rules_out_does_not_hold(bundle):
    """ABSENT is the one state that proceeds; holding on it would hold everyone."""
    result = _run(
        bundle,
        acute_findings=({"rule_id": "unstable_cardiac_decompensation", "state": "ABSENT"},),
    )
    assert result.disposition == "PROCEED"


def test_an_ordinary_case_with_no_acute_signal_generates(bundle):
    """The empty taxonomy must not mean everything holds."""
    assert _run(bundle).disposition == "PROCEED"


# Decisions 3 and 8 act where citations exist: per claim, at admission (ledger
# C8-4: the engine's own citation/registry checks were never fed by the layer-1
# gate, their only production caller). An unverified claim is withheld and
# disclosed while the plan generates; an invented registry id is never delivered
# (and, per exercise, withheld with a finding: owner decision V2-N1).


def _admitted(statement, registry_ids=("known_row",)):
    from types import SimpleNamespace

    from app.features.plan_generation.application.pipeline.admission import AdmissionMixin

    return AdmissionMixin()._admit_statements(
        [statement], [], [SimpleNamespace(exercise_id=i) for i in registry_ids]
    )


def test_an_unverified_claim_is_flagged_and_the_plan_still_generates(bundle):
    """Decision 3, as behaviour: the claim is withheld and recorded; nothing at
    the gate turns it into a hold of the plan."""
    kept, withheld, _ = _admitted(
        {"claim_path": "phases.0.note", "provenance": {"channel": "GENERAL_EVIDENCE"}}
    )
    assert kept == [] and withheld == [("phases.0.note", "EVIDENCE_NOT_VERIFIED")]
    assert _run(bundle).disposition == "PROCEED"


def test_an_exercise_citing_a_registry_row_that_does_not_exist_is_never_delivered(bundle):
    """Decision 8, as behaviour, against the same bundle that relaxed evidence."""
    assert bundle.acute_disposition_rules["EVIDENCE_NOT_VERIFIED"] == "PROCEED"
    kept, withheld, _ = _admitted(
        {"claim_path": "phases.0.exercises.0",
         "provenance": {"channel": "REGISTRY", "registry_id": "not_in_the_registry"}}
    )
    assert kept == [] and withheld == [("phases.0.exercises.0", "REGISTRY_ID_INVALID")]


def test_a_missing_fact_the_model_reports_still_reaches_the_doctor(bundle):
    """Decision 2's other half: no universal list, but a per-case safety-critical
    gap is not silently planned around — the model's own HOLD stands, because the
    engine may only make a proposed disposition stricter."""
    result = evaluate(bundle, provider="openai", model_proposed_disposition="HOLD")
    assert result.disposition == "HOLD"
