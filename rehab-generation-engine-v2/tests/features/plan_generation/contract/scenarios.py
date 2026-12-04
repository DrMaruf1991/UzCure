"""Synthetic plan-review scenarios (no PHI) for the contract tests and published fixtures.

Each scenario is a stored job: status, edit_count, episode status and the
stored result, built from the review route harness's approvable plan. The
published fixtures (contract/fixtures/jobs/*.json) are the real GET response
for each one, written by scripts/build_plan_review_contract.py.

`first` names the reason an Approve of the shown revision with an empty request
body is refused with (None: it is approved).
"""

from __future__ import annotations

import copy
from dataclasses import dataclass, field
from typing import Any

from tests.features.plan_generation.api import review_route_harness as harness


@dataclass(frozen=True)
class Scenario:
    name: str
    result: Any
    first: str | None
    status: str = "succeeded"
    edit_count: int = 0
    episode_status: str | None = "open"
    # False: the HTTP harness cannot express it (an episode row); covered by
    # the use-case equality test and published through the builder.
    via_route: bool = True
    slo_exceeded: bool = False
    # The job's requested output language (the GET serves it as `output_language`).
    language: str = "en"
    notes: dict = field(default_factory=dict)
    # LANG-2: the requested locale left not ready (the read withholds the body: `not_ready`).
    not_ready: str | None = None


def _set(body: dict, path: str, value: Any) -> dict:
    target = body
    keys = path.split(".")
    for key in keys[:-1]:
        target = target[int(key)] if isinstance(target, list) else target.setdefault(key, {})
    target[keys[-1]] = value
    return body


def plan(paths: dict[str, Any] | None = None, **top: Any) -> dict:
    """The harness's approvable plan with top-level keys and dotted paths replaced."""
    body = harness.plan(**top)
    for path, value in (paths or {}).items():
        _set(body, path, value)
    return body


def _unlabelled(**top: Any) -> dict:
    body = plan(**top)
    body["__meta"] = {}
    body["safety_alerts"] = []
    return body


def _exercise(name: str, **fields: Any) -> dict:
    return {"name": name, "sets": 2, "reps": 10, "days_per_week": 3, **fields}


def _all_media_states() -> dict:
    from app.features.plan_generation.application.media_binding import exercise_fingerprint

    bound = _exercise("Exercise A", video_url="https://media.invalid/a.mp4", has_video=True, media_state="available")
    awaiting = _exercise("Exercise B", video_url="", has_video=False, media_state="awaiting_confirmation")
    unavailable = _exercise("Exercise C", video_url="", has_video=False, media_state="unavailable")
    not_required = _exercise("Exercise D", video_url="", has_video=False, media_state="not_required")
    # A reviewed registry video native delivery refused (staging 2026-10-10): unavailable, with its reason.
    not_delivered = _exercise("Exercise E", video_url="", has_video=False, media_state="unavailable")
    # An approved internal library video bound at generation (owner media rule 1,
    # root V1): released by the plan approval, no per-exercise confirmation.
    library = _exercise("Exercise F", has_video=True, media_state="available",
                        video_url="/api/plans/jobs/job-f/media/asset-f/content")
    body = plan()
    body["phases"][0]["exercises"] = [bound, awaiting, unavailable, not_required, not_delivered, library]
    body["__meta"]["confirmed_media"] = {
        "phases.0.exercises.0": {
            "asset_id": "asset-a",
            "url": bound["video_url"],
            "exercise_fingerprint": exercise_fingerprint(bound),
        }
    }
    body["__meta"]["safety"]["media_bindings"] = [
        {"claim_path": "phases.0.exercises.1", "registry_id": "REG_B", "media_state": "DOCTOR_MAY_ADD",
         "preview_candidate_url": "https://media.invalid/b.mp4", "reason_code": "REGISTRY_MEDIA_CONTENT_REVIEW_REQUIRED"},
        {"claim_path": "phases.0.exercises.2", "registry_id": "REG_C", "media_state": "DOCTOR_MAY_ADD"},
        {"claim_path": "phases.0.exercises.3", "registry_id": "REG_D", "media_state": "NOT_REQUIRED"},
        {"claim_path": "phases.0.exercises.4", "registry_id": "REG_E", "media_state": "DOCTOR_MAY_ADD",
         "reason_code": "NATIVE_MEDIA_STORAGE_UNAVAILABLE",
         "reason": "no private stored copy of the reviewed demonstration is available"},
        {"claim_path": "phases.0.exercises.5", "registry_id": "REG_F", "media_state": "BOUND",
         "lifecycle": "library_bound", "release": "plan_approval", "reason_code": "LIBRARY_VIDEO_BOUND",
         "media_asset_id": "asset-f", "preview_candidate_url": library["video_url"],
         "bound_exercise_fingerprint": exercise_fingerprint(library)},
    ]
    return body


def _finding(fid: str, code: str, path: str, outcome: str) -> dict:
    return {"finding_id": fid, "code": code, "claim_path": path, "outcome": outcome,
            "message_key": f"finding.{code}", "detail": "", "subject": "", "detail_language": "en"}


def _needs_decision(body: dict | None = None) -> dict:
    """A plan whose one finding needs the doctor's decision: a finding the
    engine graded HOLD (domain/review_gate.needs_decision).

    The plan's safety alerts are its content and need none (minimum safety
    layer, owner 2026-10-07). REWRITTEN 2026-10-11 (root G-A): the row was a
    DOCTOR_ATTENTION contradiction, required only by a fixed code list; the
    gate requires the engine's stopping grade. A code outside the case-safety
    concern, so an acute review does not decide it.
    """
    body = plan() if body is None else body
    body["findings"] = [*(body.get("findings") or []), _finding(
        "f-decide-1", "EVIDENCE_NOT_VERIFIED", "plan_metadata.diagnosis_short", "HOLD")]
    return body


def _all_severities() -> dict:
    body = plan(drug_interactions=[{"drug": "Drug X", "exercise": "Exercise", "severity": "block", "note": ""}])
    body["findings"] = [
        _finding("f-block-1", "SYNTHETIC_HOLD", "phases.0.goal", "BLOCK"),
        _finding("f-acute-1", "ACUTE_SIGNAL_PRESENT", "plan_metadata.diagnosis_short", "DOCTOR_ATTENTION"),
        _finding("f-attn-1", "PROGRESSION_CRITERIA_UNSOURCED", "phases.0.progression_criteria", "PROCEED"),
        _finding("f-attn-2", "PROGRESSION_CRITERIA_UNSOURCED", "phases.0.regression_criteria", "PROCEED"),
    ]
    return body


def _acute(decided: bool) -> dict:
    body = plan()
    body["__meta"]["artifact"] = {
        "safety_review": {"state": "ACUTE_ACTIVATION_REVIEW", "concerns": [{"rule_id": "RULE_1"}]}
    }
    if decided:
        body["__meta"]["acute_review"] = {
            "decision": "ACTIVATION_PERMITTED", "note": "synthetic note", "revision": 1,
            "doctor_id": 7, "at": "2026-10-06T00:00:00+00:00", "concerns": ["RULE_1"],
        }
        # As the server records it: bound to the plan it permitted (P4).
        from app.features.plan_generation.application.review_binding import plan_subject

        body["__meta"]["acute_review"]["subject_fingerprint"] = plan_subject(body)
    return body


def _acute_with_gate_records() -> dict:
    """The staging hip shape (092c21f0): the acute review and the gate's own
    records of the same concern, graded HOLD, plus the review-state record."""
    body = _acute(False)
    body["findings"] = [
        _finding("f-acute-1", "ACUTE_SIGNAL_PRESENT", "", "HOLD"),
        _finding("f-acute-2", "ACUTE_SIGNAL_PRESENT", "", "HOLD"),
        _finding("f-proposed-1", "MODEL_PROPOSED_DISPOSITION", "", "HOLD"),
        _finding("f-fact-1", "REQUIRED_FACT_MISSING", "", "HOLD"),
        _finding("f-review-1", "CLINICAL_SAFETY_REVIEW", "", "PROCEED"),
        _finding("f-quote-1", "FACT_SOURCE_QUOTE_ALIGNED", "facts[2].source_quote", "PROCEED"),
    ]
    for row in body["findings"]:
        row["claim_path"] = row["claim_path"] or None
    return body


def _acute_invalidated() -> dict:
    body = _acute(False)
    body["__meta"]["review_invalidations"] = [
        {
            "kind": "acute_review", "reason": "SUBJECT_CHANGED", "revision": 2, "doctor_id": 7,
            "at": "2026-10-06T00:00:00+00:00", "confirmed_revision": 1,
            "previous": {"decision": "ACTIVATION_PERMITTED", "note": "synthetic note", "revision": 1},
        }
    ]
    return body


# ── registry safety metadata the registry never recorded (audit 2026-10-06, P6) ──
#
# Built by the production path, never by hand: a synthetic exercise_library row
# read through the repository mapping (_row_to_registry), bound by bind_media,
# the finding from registry_binding.unrecorded_safety_findings (the one builder
# the pipeline calls), its C4 row from c4_findings, and the stored job result
# from the worker's _outcome_to_result. Stored values per row:
#   (contraindications, precautions)
_REGISTRY_SAFETY_ROWS: dict[str, tuple[Any, Any]] = {
    # NULL and NULL: neither field recorded.
    "REG_SAFETY_BOTH": (None, None),
    # the null placeholder "None" is not a recorded value; precautions recorded.
    "REG_SAFETY_CONTRA": (["None"], ["Synthetic precaution"]),
    # contraindications recorded; precautions NULL.
    "REG_SAFETY_PREC": (["Synthetic contraindication"], None),
}


def _registry_row(exercise_id: str, index: int):
    from app.features.plan_generation.infrastructure.exercise_repo import _row_to_registry
    from app.models.exercise_library import ExerciseLibrary

    contraindications, precautions = _REGISTRY_SAFETY_ROWS[exercise_id]
    return _row_to_registry(ExerciseLibrary(
        exercise_id=exercise_id,
        canonical_name=f"Exercise {index}",
        display_name={"en": f"Exercise {index}", "ru": f"Упражнение {index}", "uz-Latn": f"Mashq {index}",
                      "uz-Cyrl": f"Машқ {index}"},
        instructions={"en": f"Perform exercise {index} slowly.", "ru": f"Выполняйте упражнение {index} медленно.",
                      "uz-Latn": f"Mashq {index}ni sekin bajaring.", "uz-Cyrl": f"Машқ {index}ни секин бажаринг."},
        specialty="generic", body_region="knee", category="strength", default_sets="3", default_reps="10",
        contraindications=contraindications, precautions=precautions,
        evidence_source="synthetic standard", evidence_level="B", video_status="unavailable",
        is_active=True, approval_status="approved", quality_score=100,
    ))


def _registry_safety(exercise_ids: tuple[str, ...], language: str = "en") -> dict:
    from app.features.plan_generation.application.candidate_runner import c4_findings
    from app.features.plan_generation.application.pipeline.registry_binding import (
        bind_media,
        unrecorded_safety_findings,
    )
    from app.features.plan_generation.application.ports import GenerationOutcome
    from app.features.plan_generation.domain.entities import GeneratedPlan
    from app.features.plan_generation.jobs.worker import _outcome_to_result

    registry = {eid: _registry_row(eid, i + 1) for i, eid in enumerate(exercise_ids)}
    body = plan()
    body.pop("__meta")
    body["phases"][0]["exercises"] = [
        {"exercise_id": eid, "name": "", "sets": 3, "reps": 10, "days_per_week": 5}
        for eid in exercise_ids
    ]
    bound, bindings, rebound = bind_media(body, registry, language)
    assert rebound == [], rebound
    generated = GeneratedPlan.model_validate(bound)
    generated.output_language = language
    generated.findings = c4_findings(unrecorded_safety_findings(bound, registry), language)
    return _outcome_to_result(GenerationOutcome(
        plan=generated, llm_input_tokens=0, llm_output_tokens=0, llm_cache_read_tokens=0, llm_latency_ms=0,
        estimated_cost_usd=0.0, ai_suggested_exercise_count=0,
        safety_meta={"pipeline": "three-layer", "media_bindings": bindings},
    ))


def _no_exercise() -> dict:
    return plan(phases=[{"phase_number": 1, "phase_name": "Early", "goal": "Reduce pain", "exercises": []}])


SCENARIOS: tuple[Scenario, ...] = (
    Scenario("approvable", _unlabelled(), None),
    Scenario("decisions_only", _needs_decision(), "FINDING_DISPOSITION_MISSING"),
    Scenario("empty_plan", _no_exercise(), "NO_EXERCISE"),
    Scenario("all_severities", _all_severities(), "CRITICAL_ACK_REQUIRED"),
    Scenario("all_media_states", _needs_decision(_all_media_states()), "FINDING_DISPOSITION_MISSING"),
    Scenario("acute_review_open", _acute(False), "ACUTE_REVIEW_UNDECIDED"),
    Scenario("acute_review_decided", _needs_decision(_acute(True)), "FINDING_DISPOSITION_MISSING", edit_count=1),
    # A permission an edit retired because the plan changed (P4): undecided again.
    Scenario("acute_review_invalidated", _acute_invalidated(), "ACUTE_REVIEW_UNDECIDED", edit_count=2),
    Scenario("start_date_default", _needs_decision(plan({"plan_metadata.start_date": None})),
             "FINDING_DISPOSITION_MISSING"),
    Scenario("expired_timing", _needs_decision(), "FINDING_DISPOSITION_MISSING", slo_exceeded=True),
    # one per readiness blocker reason
    Scenario("blocker_wrong_state", plan(), "WRONG_STATE", status="running"),
    Scenario("blocker_already_approved", plan(), "ALREADY_APPROVED", status="approved"),
    Scenario("blocker_plan_rejected", plan(), "PLAN_REJECTED", status="rejected"),
    Scenario("blocker_no_generated_plan", None, "NO_GENERATED_PLAN"),
    Scenario("blocker_episode_not_current", plan(), "EPISODE_NOT_CURRENT", episode_status="superseded", via_route=False),
    Scenario(
        "blocker_plan_incomplete",
        plan({"__meta.artifact": {"draft": {"cause": "GENERATION_DRAFT_PLAN_INCOMPLETE"}}}, phases=[]),
        "PLAN_INCOMPLETE",
    ),
    Scenario("blocker_draft_has_no_plan", plan(verdict="insufficient_information"), "DRAFT_HAS_NO_PLAN"),
    Scenario("blocker_required_section_blank", plan({"phases.0.goal": " "}), "REQUIRED_SECTION_BLANK"),
    # ENGINE PROCESS STATES ARE NEVER APPROVAL BLOCKERS (owner rule 2026-10-11,
    # root G-B). REWRITTEN: these were `blocker_*` scenarios refused with
    # TIMELINE_UNCONFIRMED, EXERCISE_DRAFT_UNCONFIRMED, DISCLOSURE_UNCONFIRMED,
    # SOURCE_PREPARATION_UNREVIEWED and SELF_CHECK_UNREVIEWED; each is now an
    # editable field or a record in the queue and the plan is approved.
    Scenario(
        "process_state_timeline_unconfirmed",
        plan({"__meta.artifact": {"timeline": {"state": "AWAITING_DOCTOR", "paths": ["plan_metadata.total_duration_weeks", "phases.0.duration"]}}}),
        None,
    ),
    Scenario(
        "process_state_exercise_draft_unconfirmed",
        plan({"__meta.artifact": {"exercise_drafts": {"phases.0.exercises.0": {"registry_id": ""}}}}),
        None,
    ),
    Scenario(
        "process_state_disclosure_unconfirmed",
        plan({"__meta.artifact": {"disclosure_provenance": [{"claim_path": "plan_metadata.disclosures.0", "verification": "server_source_sentence"}]}}),
        None,
    ),
    Scenario(
        "process_state_source_preparation_unreviewed",
        plan({"__meta.safety.source_preparation_notices": [{"code": "SOURCE_PREPARATION_REDACTION"}]}),
        None,
    ),
    Scenario(
        "process_state_self_check_unreviewed",
        plan({"__meta.self_check": {"ok": False, "violations": [{"code": "phase_count_mismatch"}]}}),
        None,
    ),
    # One acute concern is one decision (root G-C): the acute review decides
    # the gate's own records of the concern; they need no disposition.
    Scenario("acute_review_with_gate_records", _acute_with_gate_records(), "ACUTE_REVIEW_UNDECIDED"),
    Scenario(
        "blocker_critical_ack_required",
        _unlabelled(drug_interactions=[{"drug": "Drug X", "exercise": "Exercise", "severity": "block", "note": ""}]),
        "CRITICAL_ACK_REQUIRED",
    ),
    Scenario("blocker_finding_disposition_missing", _needs_decision(), "FINDING_DISPOSITION_MISSING"),
    # Registry safety metadata not recorded: one exercise per finding kind ...
    Scenario("registry_safety_both_not_recorded", _registry_safety(("REG_SAFETY_BOTH",)),
             None),
    Scenario("registry_safety_contraindications_not_recorded", _registry_safety(("REG_SAFETY_CONTRA",)),
             None),
    Scenario("registry_safety_precautions_not_recorded", _registry_safety(("REG_SAFETY_PREC",)),
             None),
    # ... and all three kinds in each plan language (the localized detail).
    *(
        Scenario(f"registry_safety_all_kinds_{language.replace('-', '_')}",
                 _registry_safety(tuple(_REGISTRY_SAFETY_ROWS), language),
                 None, language=language)
        for language in ("en", "ru", "uz", "uz-cyrl")
    ),
    # LANG-2: a non-English requested view that is not ready is read in its language with no
    # plan body and __meta.presentation.not_ready; approval is refused PRESENTATION_NOT_READY.
    *(
        Scenario(f"presentation_not_ready_{language.replace('-', '_')}", _unlabelled(),
                 "PRESENTATION_NOT_READY", language=language, not_ready=language)
        for language in ("ru", "uz", "uz-cyrl")
    ),
)

BY_NAME = {s.name: s for s in SCENARIOS}


def route_client(monkeypatch):
    """The review route harness. The registry's current media reviews are read
    from `exercise_library` (PostgreSQL ARRAY columns SQLite cannot create);
    the synthetic registry ids have none, which is what that read returns for
    an id with no reviewed row."""
    monkeypatch.setattr(
        "app.features.plan_generation.infrastructure.registry_media_projection.current_registry_media_reviews",
        lambda db, result: {},
    )
    return harness.build(monkeypatch)


def result_of(scenario: Scenario) -> Any:
    result = copy.deepcopy(scenario.result)
    if not isinstance(result, dict):
        return result
    # These scenarios isolate approval reasons unrelated to localization.
    # Give each fully mutated synthetic plan a current presentation contract;
    # legacy/missing/stale contracts have separate negative regressions.
    # Synthetic locale markers below test structure, never clinical fidelity.
    from tests.features.plan_generation.contract.synthetic_presentations import current_presentations

    return current_presentations(result, requested=scenario.language, not_ready=scenario.not_ready)
