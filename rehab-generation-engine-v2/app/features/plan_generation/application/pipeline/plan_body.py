"""The plan body: required sections, disclosure of empty sections, script and
homoglyph checks, pruning, dose presence, body validation and the signature.

Moved from candidate_pipeline.py unchanged, except that function-local relative
imports now name the parent package (`from ..module import`). candidate_pipeline
re-exports the names other modules import from it.
"""

from __future__ import annotations

import hashlib
import hmac
import json

from typing import Any, Iterable, Mapping

from app.features.plan_generation.application.pipeline.claim_paths import consequential_plan_leaves


# Required presence is separate from clinical verification coverage below.
# Optional sections need no invented padding, but any content the author does
# supply must receive its own verdict, including the reason for an omission.
# These are the sections a delivered plan must carry in the production shape.
# Layer 2 authors the delivered schema directly, so these are its field names
# rather than a private vocabulary something later translates.
REQUIRED_PLAN_SECTIONS: tuple[str, ...] = (
    "phases",
    "medication_schedule",
    "drug_interactions",
    "safety_alerts",
)


# Of those, the ones an empty list cannot answer.
#
# An empty required phase or safety section is not usable. Optional disclosures
# remain optional; clinical coverage does not make an empty list an instruction
# or require the author to manufacture content to fill it.
NON_EMPTY_PLAN_SECTIONS: tuple[str, ...] = (
    "phases",
    "safety_alerts",
)


# Scalars the delivered plan must carry, checked separately because a string is
# not a list and "present but blank" is not an answer for any of them.
REQUIRED_PLAN_SCALARS: tuple[str, ...] = ("plan_metadata",)


# A SECTION THE VERIFIER EMPTIED IS THE DOCTOR'S TO WRITE, NOT A LOST PLAN.
# Withholding an unsupported safety sentence is the system working; throwing
# away the two phases and four exercises beside it is not (staging job
# 7b339519, 2026-09-07). The section is delivered empty with the reason
# stated, and approval is refused until the doctor writes it. `phases` is
# not among them: a plan with no exercises leaves a doctor nothing to
# complete.
DOCTOR_COMPLETABLE_SECTIONS: frozenset[str] = frozenset({"safety_alerts"})

# THE ONE DEFINITION of the phase fields a doctor writes when verification
# removed them, read by the deliverable check below and by approval
# (approval_use_case._blank_required_leaves), which refuses each one blank. Two
# definitions made a verification-withheld phase goal "structural" here and a
# doctor's question at approval (R-W7-1, staging 3ca82bca).
DOCTOR_WRITTEN_PHASE_FIELDS: tuple[str, ...] = ("phase_name", "goal", "exercises")


# Clinical sections a plan carries. Names only: nothing here decides what
# belongs in any of them, only that one which ends up empty must be explained.
# `goals` (ledger HX CB§12, OM-80): plan-level goals existed in the author
# schema and were empty on 3 of 4 live plans with no reason on the record.
_DISCLOSABLE_SECTIONS: tuple[str, ...] = (
    "goals",
    "reassessment",
    "medication_schedule",
    "safety_alerts",
    "diet_plan",
    "drug_interactions",
)


def undisclosed_empty_sections(plan: Mapping[str, Any], withheld_paths: Iterable[str]) -> list[str]:
    """Sections that ended up empty with nothing on the record saying why.

    Production job 28bcc48c delivered a plan for a post-stroke patient on five
    medications with two clinical sections empty and absent from
    `omitted_sections`, while `reassessment` was empty for a RECORDED reason —
    verification withheld it. On the doctor's screen all three read the same:
    blank.

    A section is explained when the author disclosed it in `omitted_sections`
    or when a withhold names it. Anything else is a gap nobody was told about.
    """
    withheld = {str(path).split(".")[0] for path in withheld_paths}
    disclosed = {
        str((row or {}).get("section") or row or "").strip().lower()
        for row in (plan.get("omitted_sections") or [])
    }
    disclosed.update(
        str(key) for row in (plan.get("omitted_sections") or [])
        if isinstance(row, Mapping)
        for key in (row.get("section_keys") or [])
    )
    gaps: list[str] = []
    for section in _DISCLOSABLE_SECTIONS:
        value = plan.get(section)
        empty = (
            value is None or value == "" or (isinstance(value, (list, tuple, dict)) and not value)
        )
        if not empty or section in withheld:
            continue
        if section.lower() in disclosed or any(
            section.replace("_", " ") in text for text in disclosed
        ):
            continue
        gaps.append(section)
    return gaps


def repair_plan_homoglyphs(plan: Any) -> tuple[dict[str, Any], list[str]]:
    """Fold Latin lookalikes inside otherwise-Cyrillic words, everywhere a human
    reads the plan.

    Skips the fields that are not prose — identifiers, URLs, citations and the
    author's declared untranslated names — for the same reason the language
    check skips them: a codepoint in an id or a published title is not a
    spelling mistake to correct.
    """
    from app.features.plan_generation.infrastructure.language_check import repair_homoglyphs

    skip = {
        "exercise_id",
        "registry_id",
        "video_url",
        "url",
        "pmid",
        "doi",
        "evidence_source",
        "evidence_level",
        "registry_provenance",
        "instructions_basis",
        "untranslated_terms",
        "claim_path",
        "source_id",
        "section_keys",
        "output_language",
    }
    repaired: list[str] = []

    def walk(node: Any, key: str | None = None) -> Any:
        if isinstance(node, str):
            if key in skip:
                return node
            fixed, changed = repair_homoglyphs(node)
            repaired.extend(word for word in changed if word not in repaired)
            return fixed
        if isinstance(node, list):
            return [walk(item, key) for item in node]
        if isinstance(node, Mapping):
            return {k: (v if k in skip else walk(v, str(k))) for k, v in node.items()}
        return node

    return walk(plan), repaired


# LEAVES WITH NO NEUTRAL VALUE (C.6-1). A required integer cannot be pruned to
# "nothing": pruning it to None makes the body an invalid plan. The authored
# value is delivered, named unverified, for the doctor to confirm. ONE
# definition for every path that prunes - the finished run's delivery and the
# draft's verified remainder. The remainder re-derived its own unsupported set
# without this exception, pruned the cap to None, failed plan validation and
# discarded every SUPPORTED leaf with it (candidate04: the verified diagnosis
# "rehabilitation after joint surgery" became an empty draft).
DELIVERED_UNVERIFIED_LEAVES = frozenset({"plan_metadata.post_discharge_cap_weeks"})


def prune_plan(plan: Any, withheld_paths: Iterable[str]) -> dict[str, Any]:
    """Remove only exact server-enumerated clinical units, at original indices.

    Author-statement identifiers are not deletion capabilities. The same
    enumeration that creates content questions governs deletion, including
    nested phase fields and clinical metadata introduced by future schemas.
    """
    body = json.loads(json.dumps(plan or {}))
    withheld = set(withheld_paths)
    # An empty repaired value can still receive a NOT_APPLICABLE/unsupported
    # verdict. Withholding that existing clinical unit is a harmless no-op,
    # while unknown paths, identity fields and nonempty parents stay forbidden.
    invalid = withheld - set(consequential_plan_leaves(body, include_empty=True))
    if invalid:
        raise ValueError(f"not a server-enumerated clinical leaf: {sorted(invalid)}")
    from ..claim_provenance_projection import removed_plan_units

    withheld = removed_plan_units(body, withheld)

    def blank(value: Any) -> Any:
        if isinstance(value, str):
            return ""
        if isinstance(value, list):
            return []
        if isinstance(value, dict):
            return {}
        return None

    def walk(value: Any, path: str = "") -> Any:
        if path in withheld:
            if path == "plan_metadata.start_date":
                # A refused calendar value is unknown, not an invalid ISO date.
                # Approval separately requires the doctor to complete this field.
                return None
            return blank(value)
        if isinstance(value, dict):
            return {
                key: walk(child, f"{path}.{key}" if path else key) for key, child in value.items()
            }
        if isinstance(value, list):
            return [
                walk(child, f"{path}.{index}")
                for index, child in enumerate(value)
                if f"{path}.{index}" not in withheld
            ]
        return value

    return walk(body)


# HOW MUCH, not how often. The old check asked whether any of eight KEYS was
# present, and two of them (`frequency`, `days_per_week`) are required keys of
# the strict author schema, so no schema-valid row could ever fail it: 14 of
# 64 live AI exercises were delivered with no sets, reps, hold or duration
# (PL-4). An amount is a stated number in one of these fields. A schedule, an
# intensity label or a rest interval is not an amount of the exercise itself.
_DOSE_AMOUNT_KEYS: tuple[str, ...] = ("sets", "reps", "hold_seconds", "duration_minutes")


EXERCISE_DOSE_FINDING = "exercise_dose_awaiting_doctor"


def _states_amount(value: Any) -> bool:
    if isinstance(value, bool):
        return False
    if isinstance(value, (int, float)):
        return value > 0
    if isinstance(value, str):
        try:
            return float(value.strip()) > 0
        except ValueError:
            return False
    return False


def undosed_exercise_paths(
    plan: Any, withheld: Iterable[str] = ()
) -> list[str]:
    """Delivered exercises whose delivered body states no amount at all.

    `withheld` is the closed set of withheld units (removed_plan_units): an
    exercise inside it is not delivered, and a withheld dose field is not a
    delivered amount. Returns authored paths, the coordinates every other
    finding of this run uses.
    """
    removed = set(withheld)
    found: list[str] = []
    phases = (plan or {}).get("phases") if isinstance(plan, dict) else None
    for pi, phase in enumerate(phases or []):
        if not isinstance(phase, dict) or f"phases.{pi}" in removed:
            continue
        for ei, exercise in enumerate(phase.get("exercises") or []):
            path = f"phases.{pi}.exercises.{ei}"
            if not isinstance(exercise, dict) or path in removed:
                continue
            if not any(
                _states_amount(exercise.get(key)) and f"{path}.{key}" not in removed
                for key in _DOSE_AMOUNT_KEYS
            ):
                found.append(path)
    return found


# ── cadence (CAD) ─────────────────────────────────────────────────────────
# HOW OFTEN is a prescription too. Delivery refuses an exercise whose weekly
# cadence is not stated (plan_writer CADENCE_NOT_STATED), so leaving it out of
# the generation-time check moved the question to the approval click: 11 of 24
# staging exercises (2026-10-10, engine 61743d5) were delivered with
# days_per_week null and no finding. The localized `frequency` label is the
# label OF the stated cadence; without one it is not a prescription, and the
# author filled it with prose about its own absence ("Weekly frequency to be
# confirmed", "Schedule to be confirmed.").
DOSE_REASON_NO_AMOUNT = "no_amount"
DOSE_REASON_NO_CADENCE = "no_cadence"
DOSE_REASON_NO_AMOUNT_NO_CADENCE = "no_amount_no_cadence"
CADENCE_LABEL_GATE = "cadence_label_without_cadence"


def _states_cadence(exercise: Mapping[str, Any]) -> bool:
    from app.services.exercise_schedule import resolve_days_per_week

    value = exercise.get("days_per_week")
    return not isinstance(value, bool) and resolve_days_per_week(value) is not None


def _delivered_exercises(plan: Any, withheld: Iterable[str] = ()):
    removed = set(withheld)
    phases = (plan or {}).get("phases") if isinstance(plan, dict) else None
    for pi, phase in enumerate(phases or []):
        if not isinstance(phase, dict) or f"phases.{pi}" in removed:
            continue
        for ei, exercise in enumerate(phase.get("exercises") or []):
            path = f"phases.{pi}.exercises.{ei}"
            if isinstance(exercise, dict) and path not in removed:
                yield path, exercise


def uncadenced_exercise_paths(plan: Any, withheld: Iterable[str] = ()) -> list[str]:
    """Delivered exercises whose weekly cadence (days_per_week 1-7) is not stated."""
    return [path for path, exercise in _delivered_exercises(plan, withheld) if not _states_cadence(exercise)]


def drop_cadence_labels(plan: dict[str, Any]) -> list[str]:
    """Empty, in place, the frequency label of every exercise that states no cadence.

    Structural, not a reading of the words: a label is delivered only beside
    the value it labels. Returns the emptied `<exercise>.frequency` paths.
    """
    emptied = []
    for path, exercise in _delivered_exercises(plan):
        if not _states_cadence(exercise) and str(exercise.get("frequency") or "").strip():
            exercise["frequency"] = ""
            emptied.append(f"{path}.frequency")
    return emptied


def dose_awaiting_findings(
    plan: Any, withheld: Iterable[str], subjects_for: Any
) -> list[dict[str, Any]]:
    """One EXERCISE_DOSE_FINDING per reason: no amount, no cadence, or neither.

    Authored coordinates, like every other finding of the run. Each row carries
    its reason, so the doctor reads what is missing on that exercise.
    """
    withheld = set(withheld)
    no_amount = set(undosed_exercise_paths(plan, withheld))
    no_cadence = set(uncadenced_exercise_paths(plan, withheld))
    groups: dict[str, list[str]] = {}
    for path, _ in _delivered_exercises(plan, withheld):
        if path in no_amount and path in no_cadence:
            groups.setdefault(DOSE_REASON_NO_AMOUNT_NO_CADENCE, []).append(path)
        elif path in no_amount:
            groups.setdefault(DOSE_REASON_NO_AMOUNT, []).append(path)
        elif path in no_cadence:
            groups.setdefault(DOSE_REASON_NO_CADENCE, []).append(path)
    missing = {
        DOSE_REASON_NO_AMOUNT: "no sets, repetitions, hold time or duration",
        DOSE_REASON_NO_CADENCE: "no number of days a week",
        DOSE_REASON_NO_AMOUNT_NO_CADENCE: "no amount and no number of days a week",
    }
    return [
        {
            "kind": EXERCISE_DOSE_FINDING,
            "outcome": "PROCEED",
            "reason": reason,
            "detail": (
                f"{len(paths)} delivered exercise(s) state {missing[reason]}; the doctor states "
                "the dose or removes the exercise before approval"
            ),
            "paths": paths,
            "subjects": subjects_for(paths, plan=plan),
        }
        for reason, paths in groups.items()
    ]


def _phase_length_days(phase: Mapping[str, Any]) -> int | None:
    """The phase length in days, from the number the author states or its prose.

    The same rule the plan writer applies, so a plan that passes validation is a
    plan the delivery gate can schedule. Keeping the two apart is what let a
    generation succeed and an approval fail.
    """
    from app.services.prescription_time import exact_duration_days

    stated = phase.get("duration_days")
    if isinstance(stated, bool):
        stated = None
    if isinstance(stated, (int, float)) and 0 < int(stated) <= 2_147_483_647:
        return int(stated)
    return exact_duration_days(str(phase.get("duration") or ""), ordinal_span=True)


def validate_plan_body(plan: Any, *, doctor_completable: bool = False,
                       server_bound_media: bool = False) -> list[str]:
    """What is structurally wrong with this plan, named field by field.

    The tool schema already constrains the model at the provider boundary, and
    this checks the same thing again on the server. That is not belt and braces
    for its own sake: the boundary is enforced by whoever answers the call, and
    the server must not depend on a provider having done its job. It is
    deliberately narrow and hand-written — it asserts the sections the contract
    requires and the shape of an exercise, and nothing about clinical content.

    Returns the problems; an empty list means the body is usable.
    """
    problems: list[str] = []
    if not isinstance(plan, dict):
        return ["plan is not an object"]
    for scalar in REQUIRED_PLAN_SCALARS:
        value = plan.get(scalar)
        if doctor_completable and scalar in DOCTOR_COMPLETABLE_SECTIONS:
            continue
        if scalar not in plan:
            problems.append(f"plan.{scalar} is missing")
        elif isinstance(value, str) and not value.strip():
            problems.append(f"plan.{scalar} is blank")
        elif isinstance(value, dict) and not value:
            problems.append(f"plan.{scalar} is empty")
    for section in REQUIRED_PLAN_SECTIONS:
        if section not in plan:
            problems.append(f"plan.{section} is missing")
            continue
        value = plan[section]
        # PRESENT IS NOT THE SAME AS ANSWERED. The check was `key in dict`, so
        # `red_flags: []`, `monitoring: None` and `goals: "yes"` all passed and
        # delivered a plan that answered none of them. A required section is a
        # question, and an empty list is not an answer to it.
        if not isinstance(value, list):
            problems.append(f"plan.{section} is {type(value).__name__}, not a list")
        elif not value and section in NON_EMPTY_PLAN_SECTIONS:
            if doctor_completable and section in DOCTOR_COMPLETABLE_SECTIONS:
                continue
            problems.append(f"plan.{section} is empty; the section is required")
    phases = plan.get("phases")
    if not isinstance(phases, list) or not phases:
        problems.append("plan.phases is empty; a plan with no phase is not a plan")
        return problems
    for index, phase in enumerate(phases):
        if not isinstance(phase, dict):
            problems.append(f"plan.phases.{index} is not an object")
            continue
        for key in ("phase_number", "phase_name", "goal", "exercises"):
            if key not in phase:
                problems.append(f"plan.phases.{index}.{key} is missing")
        if not isinstance(phase.get("phase_number"), int):
            problems.append(f"plan.phases.{index}.phase_number is not a number")
        for key in ("phase_name", "goal"):
            if not str(phase.get(key) or "").strip() and not (
                doctor_completable and key in DOCTOR_WRITTEN_PHASE_FIELDS
            ):
                problems.append(f"plan.phases.{index}.{key} is empty")
        # A PHASE THE SERVER CANNOT SCHEDULE CANNOT REACH A PATIENT, and the
        # place to say so is here, not at the doctor's approval click. The
        # delivery gate refuses a phase-1 length it cannot read; that refusal
        # arrived as a 409 after a full review because generation never checked
        # it (job 66dccc40, Uzbek Cyrillic, 2026-09-07).
        if index == 0 and _phase_length_days(phase) is None:
            problems.append(
                f"plan.phases.{index} states no length the schedule can use "
                "(duration_days, or a duration the server can read)"
            )
        # A PHASE WITH NO EXERCISE IS NOT A REHABILITATION PHASE. The array had
        # no minimum, so an empty one delivered a phase a patient cannot do.
        # An AUTHOR that writes none is refused; a phase VERIFICATION emptied is
        # the doctor's to complete (doctor_completable, ledger HX L-06), as an
        # emptied safety section is.
        if not (phase.get("exercises") or []) and not (doctor_completable and "exercises" in DOCTOR_WRITTEN_PHASE_FIELDS):
            problems.append(f"plan.phases.{index}.exercises is empty")
        for exercise_index, exercise in enumerate(phase.get("exercises") or []):
            where = f"plan.phases.{index}.exercises.{exercise_index}"
            if not isinstance(exercise, dict):
                problems.append(f"{where} is not an object")
                continue
            if not str(exercise.get("name") or "").strip():
                problems.append(f"{where}.name is empty")
            # A MISSING DOSE IS NOT A STRUCTURAL FAULT. It is a precise
            # question for the doctor on that exercise
            # (`undosed_exercise_paths`, finding EXERCISE_DOSE_FINDING), so
            # one undosed exercise never discards a plan (generate broadly,
            # warn precisely).
            # MEDIA IS THE SERVER'S TO BIND. An author that can name a video is
            # an author that can prefer the exercises which have one, so any key
            # that could carry one is refused here — a deny list naming only
            # `video` let `video_url` and `demonstration` through.
            named_media = sorted(
                key
                for key in exercise
                if "video" in key.lower()
                or "media" in key.lower()
                or "demonstration" in key.lower()
            )
            if named_media and not server_bound_media:
                problems.append(f"{where} carries media the author may not choose: {named_media}")
    return problems


# The only fields a signature does not cover, and why each one is exempt.
#
# `artifact_signature` cannot cover itself. The three approval fields are the
# RECORD OF THE DECISION rather than the thing decided about: they change when a
# doctor approves, and if they were signed the approval would invalidate the
# signature it had just been taken over.
#
# Everything else is content, and the exemption list is written as a DENY list
# for that reason. An allowlist signs what someone remembered to add, so a field
# introduced later is silently unsigned — which is how "withheld: []" could be
# edited to hide that claims were withheld and still carry an approved
# signature. A deny list fails the other way: a new field is signed by default,
# and forgetting is safe.
UNSIGNED_ARTIFACT_FIELDS: frozenset[str] = frozenset(
    {"artifact_signature", "approval_state", "approved_by", "approved_at"}
)


def signable_payload(artifact: dict[str, Any]) -> dict[str, Any]:
    """Everything about this artifact that a doctor is approving."""
    return {key: value for key, value in artifact.items() if key not in UNSIGNED_ARTIFACT_FIELDS}


# KEYED, BECAUSE AN UNKEYED HASH PROVES NO AUTHORITY (audit R8).
#
# The signature was sha256 over the canonical JSON. Anyone with write access to
# the database could edit a stored artifact (drop a withheld claim, change a
# dose) and recompute a "valid" signature, so the approval binding proved only
# that someone ran sha256. It is now HMAC-SHA256 under ARTIFACT_SIGNING_KEY, a
# secret the database does not hold. In a real deployment (DEPLOYMENT_CLASS
# staging/production) a missing key is a hard error and only the keyed form
# verifies; local/test without a key keep the legacy unkeyed hex so fixtures
# stay meaningful.
SIGNATURE_SCHEME = "hs256v1:"


class ArtifactSigningKeyMissing(RuntimeError):
    """A real deployment tried to sign or verify without ARTIFACT_SIGNING_KEY."""


def _canonical_bytes(payload: dict[str, Any]) -> bytes:
    return json.dumps(signable_payload(payload), ensure_ascii=False, sort_keys=True).encode("utf-8")


def legacy_artifact_signature(payload: dict[str, Any]) -> str:
    """The pre-R8 unkeyed sha256. Only the re-sign maintenance script and
    development/test signing use it; strict deployments never accept it."""
    return hashlib.sha256(_canonical_bytes(payload)).hexdigest()


def _signing_state() -> tuple[bytes | None, bool]:
    from app.core.config import settings

    secret = getattr(settings, "ARTIFACT_SIGNING_KEY", None)
    raw = secret.get_secret_value() if secret is not None else ""
    # S1/ENV-1: strict exactly when this is a real deployment (DEPLOYMENT_CLASS),
    # never by the ENVIRONMENT label (staging ran "development" and accepted
    # unkeyed legacy signatures).
    from app.core.deployment_class import real_deployment

    strict = real_deployment(getattr(settings, "DEPLOYMENT_CLASS", None) or "")
    return (raw.encode("utf-8") if raw else None), strict


def keyed_artifact_signature(payload: dict[str, Any], key: bytes) -> str:
    return SIGNATURE_SCHEME + hmac.new(key, _canonical_bytes(payload), hashlib.sha256).hexdigest()


def artifact_signature(payload: dict[str, Any]) -> str:
    """A keyed fingerprint of exactly what a doctor is being asked to approve.

    Pass the whole artifact and it signs everything but the approval record;
    pass a payload and it signs that. Approval binds to this value, so an
    artifact that changes after approval cannot be delivered as the approved one.
    """
    key, strict = _signing_state()
    if key:
        return keyed_artifact_signature(payload, key)
    if strict:
        raise ArtifactSigningKeyMissing(
            "ARTIFACT_SIGNING_KEY is not set; a staging/production deployment must not "
            "sign plan artifacts with an unkeyed hash."
        )
    return legacy_artifact_signature(payload)


def signature_matches(payload: dict[str, Any], claimed: Any) -> bool:
    """Whether `claimed` is a valid signature of `payload`, in constant time.

    Strict deployments accept only the keyed `hs256v1:` form; a legacy unkeyed
    value is rejected there because anyone could have computed it.
    """
    if not isinstance(claimed, str) or not claimed:
        return False
    key, strict = _signing_state()
    if claimed.startswith(SIGNATURE_SCHEME):
        if not key:
            if strict:
                raise ArtifactSigningKeyMissing(
                    "ARTIFACT_SIGNING_KEY is not set; cannot verify a plan artifact signature."
                )
            return False
        expected = keyed_artifact_signature(payload, key)
    else:
        if strict:
            return False
        expected = legacy_artifact_signature(payload)
    return hmac.compare_digest(expected.encode("utf-8"), claimed.encode("utf-8"))
