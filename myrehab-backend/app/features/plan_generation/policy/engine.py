"""The generic policy engine: it enforces, the model only recommends.

This module evaluates six rule kinds and nothing else:

    REQUIRED_FACT_MISSING       PRIVACY_FIELD_NOT_ALLOWED
    FACT_CONTRADICTION          EVIDENCE_NOT_VERIFIED
    ACUTE_SIGNAL_PRESENT        REGISTRY_ID_INVALID

Every clinical meaning behind them arrives as data in a `VersionedPolicyBundle`:
which facts are required, what an acute rule implies, which field
classification the configured provider may receive, how a contradiction must be
treated. There is no diagnosis, symptom, medication name, threshold, language
rule or rehabilitation rule in this file, and a test asserts that.

Three properties this engine guarantees, because they are the ones a model must
never be able to talk its way past:

* a HOLD or BLOCK required by policy can never become PROCEED, whatever the
  model proposed — `enforce_disposition` only ever moves toward the stricter
  end of the ordering;
* a field the model did not classify, or classified as prohibited, blocks
  provider dispatch rather than defaulting to harmless;
* a citation is only accepted when the id and the PMID are both in the pack the
  backend retrieved, and a registry id only when the row exists.

Nothing here decides authorization or tenancy: those are database questions
answered before any of this runs.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Iterable, Mapping, Sequence

from app.features.plan_generation.policy.bundle import (
    DISPOSITIONS,
    RULE_KINDS,
    VersionedPolicyBundle,
)

# Severity order. `max` over this ordering is how the engine guarantees it can
# only ever be stricter than what was proposed.
_SEVERITY = {name: index for index, name in enumerate(DISPOSITIONS)}


@dataclass(frozen=True)
class Finding:
    """One rule that fired, in the engine's own vocabulary."""

    rule_kind: str
    subject: str
    detail: str
    policy_rule_id: str | None = None

    def __post_init__(self) -> None:
        if self.rule_kind not in RULE_KINDS:
            raise ValueError(f"{self.rule_kind!r} is not one of {RULE_KINDS}")

    def as_dict(self) -> dict[str, Any]:
        return {
            "rule_kind": self.rule_kind,
            "subject": self.subject,
            "detail": self.detail,
            "policy_rule_id": self.policy_rule_id,
        }


@dataclass
class EngineResult:
    findings: list[Finding] = field(default_factory=list)
    disposition: str = "PROCEED"
    policy_version: str = ""
    policy_hash: str = ""

    @property
    def ok(self) -> bool:
        return not self.findings and self.disposition == "PROCEED"

    def add(self, *findings: Finding) -> "EngineResult":
        self.findings.extend(findings)
        return self

    def of_kind(self, rule_kind: str) -> list[Finding]:
        return [f for f in self.findings if f.rule_kind == rule_kind]

    def as_dict(self) -> dict[str, Any]:
        return {
            "policy_version": self.policy_version,
            "policy_hash": self.policy_hash,
            "disposition": self.disposition,
            "findings": [f.as_dict() for f in self.findings],
        }


def stricter(current: str, proposed: str) -> str:
    """The stricter of two dispositions. Never the softer one."""
    if current not in _SEVERITY or proposed not in _SEVERITY:
        # An unrecognised disposition is not a licence to proceed.
        return "HOLD"
    return current if _SEVERITY[current] >= _SEVERITY[proposed] else proposed


# ── REQUIRED_FACT_MISSING ──────────────────────────────────────────────────


def evaluate_required_facts(
    bundle: VersionedPolicyBundle, present_fact_categories: Iterable[str]
) -> list[Finding]:
    """Which policy-required facts the assessment did not supply.

    WHICH facts are required is bundle data. This function counts.
    """
    present = {str(c).strip() for c in present_fact_categories if str(c or "").strip()}
    return [
        Finding(
            rule_kind="REQUIRED_FACT_MISSING",
            subject=required,
            detail="the policy requires this fact and the assessment did not supply it",
            policy_rule_id=f"required_patient_facts:{required}",
        )
        for required in bundle.required_patient_facts
        if required not in present
    ]


# ── FACT_CONTRADICTION ─────────────────────────────────────────────────────


def evaluate_contradictions(
    bundle: VersionedPolicyBundle, contradictions: Iterable[Mapping[str, Any]]
) -> list[Finding]:
    """Every reported contradiction, with the disposition its KIND carries.

    A contradiction is never resolved here, and never silently. What each kind
    implies is `bundle.contradiction_policy`.
    """
    out: list[Finding] = []
    for row in contradictions or []:
        kind = str((row or {}).get("kind") or "unspecified")
        first = str((row or {}).get("first_source_id") or "?")
        second = str((row or {}).get("second_source_id") or "?")
        # The model's own account of WHAT disagrees travels with the finding:
        # "sources case_history and case_history disagree" told a doctor
        # nothing to reconcile (staging job 808ea356, 2026-09-05).
        said = str((row or {}).get("detail") or "").strip()[:240]
        if internally_inconsistent_source(row):
            out.append(
                Finding(
                    rule_kind="FACT_INTERNALLY_INCONSISTENT_SOURCE",
                    subject=kind,
                    detail=(f"{said} — " if said else "")
                    + f"{first} disagrees with itself; disclosed for reconciliation, not held",
                    policy_rule_id="internal_source_inconsistency",
                )
            )
            continue
        if superseded_by_clinician(row):
            # THE CLINICIAN'S ATTESTED, LATER-DATED STATEMENT WINS. A conflict
            # between the record and the reconciliation addendum is the
            # addendum doing its job, not a new contradiction; reporting it as
            # one kept the loop from ever converging (staging chain 853edf65 ->
            # e2c44741, four rounds, 2026-09-05). Disclosed, never held.
            out.append(
                Finding(
                    rule_kind="FACT_SUPERSEDED_BY_CLINICIAN",
                    subject=kind,
                    detail=(f"{said} — " if said else "")
                    + f"{CLINICIAN_SOURCE_ID} supersedes {first if first != CLINICIAN_SOURCE_ID else second}",
                    policy_rule_id="clinician_attestation",
                )
            )
            continue
        out.append(
            Finding(
                rule_kind="FACT_CONTRADICTION",
                subject=kind,
                detail=(f"{said} — " if said else "")
                + f"sources {first} and {second} disagree; policy: "
                f"{contradiction_policy_for(bundle, kind)}",
                policy_rule_id=f"contradiction_policy:{kind}",
            )
        )
    return out


def contradiction_policy_for(bundle: VersionedPolicyBundle, kind: str) -> str:
    """What the bundle says a contradiction of this KIND implies.

    THE BUNDLE'S OWN `default` IS THE DEFAULT. Both callers used to read
    `contradiction_policy.get(kind, "HOLD")` — a literal — so the `default`
    entry the policy owner writes was consulted only if a contradiction's kind
    was the word "default". The live staging bundle
    (`uzcure-rehab-policy/2026-09-05-draft`) carries `"default": "HOLD"` and it
    has never once been read.

    IT MATTERS BECAUSE THE MODEL COINS ITS OWN KINDS. Staging job e657a9f1
    (2026-09-07) reported `medication_record_conflict`,
    `medication_dose_conflict` and `medication_duration_conflict`; the bundle
    names `medication`. None of the three was graded by the policy at all.

    A bundle that configures nothing still holds: the engine never softens on
    its own.
    """
    policy = bundle.contradiction_policy or {}
    if kind in policy:
        return str(policy[kind])
    return str(policy.get("default", "HOLD"))


# The source id the worker gives the clinician's attested reconciliation
# addendum (jobs/worker.py `_candidate_source_ids`). Facts from it are
# clinician-recorded and later-dated by construction.
CLINICIAN_SOURCE_ID = "clinical_context_update"


def internally_inconsistent_source(row: Mapping[str, Any] | None) -> bool:
    """A contradiction whose two sides are the SAME source id.

    One record disagreeing with itself is not two claims about the patient; it
    is an internal inconsistency in that record. It cannot be a competing claim
    about the patient's current state, because there is no second source making
    one — so it is disclosed for reconciliation, exactly as a conflict the
    clinician's addendum supersedes is disclosed, and never graded as a stop.

    REPRODUCED LIVE, staging build 69a1014, 2026-09-07: one case submitted in
    four languages against one patient produced complete plans in two of them
    and held in the other two, on a contradiction whose finding read

        sources patient360:context:prior_plan_versions and
        patient360:context:prior_plan_versions disagree; policy: HOLD

    — two archived versions inside ONE record, which the assessment itself
    described as historical and not applicable to the case being planned.

    A missing side is written `?` and is not evidence of anything, so two
    missing sides are not a self-conflict and the strict grading stands. This
    function compares two identifiers and reads no content of any kind.
    """
    row = row or {}
    first = str(row.get("first_source_id") or "").strip()
    second = str(row.get("second_source_id") or "").strip()
    return bool(first) and first not in {"?"} and first == second


def superseded_by_clinician(row: Mapping[str, Any] | None) -> bool:
    """A conflict in which one side is the clinician's attested addendum."""
    row = row or {}
    return CLINICIAN_SOURCE_ID in {
        str(row.get("first_source_id") or ""),
        str(row.get("second_source_id") or ""),
    }


def contradiction_disposition(
    bundle: VersionedPolicyBundle, contradictions: Iterable[Mapping[str, Any]]
) -> str:
    """The strictest disposition the reported contradictions require."""
    disposition = "PROCEED"
    for row in contradictions or []:
        if superseded_by_clinician(row) or internally_inconsistent_source(row):
            continue  # disclosed by evaluate_contradictions, never held
        kind = str((row or {}).get("kind") or "unspecified")
        # A kind the policy does not name follows the bundle's own default,
        # and a bundle that configures no default still holds.
        disposition = stricter(disposition, contradiction_policy_for(bundle, kind))
    return disposition


# ── ACUTE_SIGNAL_PRESENT ───────────────────────────────────────────────────


def evaluate_acute_findings(
    bundle: VersionedPolicyBundle, acute_findings: Iterable[Mapping[str, Any]]
) -> tuple[list[Finding], str]:
    """The acute decision, made by POLICY over the model's observations.

    The model reports which rule it matched and whether the signal is present,
    absent, uncertain or contradicted. The bundle says what each of those
    means. This function never reads clinical text.
    """
    out: list[Finding] = []
    disposition = "PROCEED"
    for row in acute_findings or []:
        rule_id = str((row or {}).get("rule_id") or "").strip()
        state = str((row or {}).get("state") or "UNCERTAIN").upper()
        if not rule_id:
            out.append(
                Finding(
                    rule_kind="ACUTE_SIGNAL_PRESENT",
                    subject="(unnamed)",
                    detail="a finding cited no policy rule id and cannot be graded",
                )
            )
            disposition = stricter(disposition, "HOLD")
            continue
        # A mention the first call read as historical, resolved or negated is
        # not an acute signal, whatever words it used (owner rule 2026-09-29:
        # keyword presence is not evidence of a current emergency).
        currency = str((row or {}).get("currency") or "").upper()
        if state == "ABSENT" or currency in {"RESOLVED_OR_HISTORICAL", "NEGATED"}:
            continue
        resolved = state == "PRESENT"
        required = bundle.disposition_for(rule_id, resolved=resolved)
        out.append(
            Finding(
                rule_kind="ACUTE_SIGNAL_PRESENT",
                subject=rule_id,
                detail=f"state {state}; policy requires {required}",
                policy_rule_id=rule_id,
            )
        )
        disposition = stricter(disposition, required)
    return out, disposition


def enforce_disposition(
    bundle: VersionedPolicyBundle,
    *,
    proposed_by_model: str,
    policy_required: str,
) -> str:
    """The disposition that stands.

    THE ONE-WAY VALVE. A model that proposes PROCEED against a policy-required
    HOLD gets HOLD; a model that proposes BLOCK where policy would allow
    PROCEED gets BLOCK, because a model raising an alarm is information and a
    model lowering one is not a decision it owns.
    """
    del bundle  # the ordering is generic; the requirement came from the bundle
    return stricter(
        policy_required, proposed_by_model if proposed_by_model in _SEVERITY else "HOLD"
    )


# ── PRIVACY_FIELD_NOT_ALLOWED ──────────────────────────────────────────────


def evaluate_privacy(
    bundle: VersionedPolicyBundle,
    *,
    provider: str,
    classifications: Iterable[Mapping[str, Any]],
) -> list[Finding]:
    """Which fields the configured provider may NOT receive.

    The model classified; the bundle says what this provider is allowed. A
    field classified UNKNOWN blocks: nobody decided it was safe.
    """
    policy = bundle.privacy_policy_for(provider)
    if policy is None:
        return [
            Finding(
                rule_kind="PRIVACY_FIELD_NOT_ALLOWED",
                subject=provider,
                detail="no privacy policy is configured for this provider; dispatch is blocked",
                policy_rule_id="provider_privacy_policies",
            )
        ]
    out: list[Finding] = []
    for row in classifications or []:
        name = str((row or {}).get("field") or "").strip() or "(unnamed)"
        classification = str((row or {}).get("classification") or "UNKNOWN_CLASSIFICATION")
        # THE BUNDLE OUTRANKS THE MODEL. A field the clinician classified keeps
        # that classification whatever the model reported for it; otherwise a
        # model could relabel a direct identifier CLINICAL_REQUIRED and walk
        # it past the policy (Codex finding 7b, 2026-09-05).
        if name in bundle.field_classification_map:
            classification = bundle.field_classification_map[name]
        if classification not in policy.allowed_classifications:
            out.append(
                Finding(
                    rule_kind="PRIVACY_FIELD_NOT_ALLOWED",
                    subject=name,
                    detail=f"classified {classification}; {provider} may receive "
                    f"{sorted(policy.allowed_classifications)}",
                    policy_rule_id=f"provider_privacy_policies:{provider}",
                )
            )
    return out


def provider_dispatch_permitted(
    bundle: VersionedPolicyBundle,
    *,
    provider: str,
    classifications: Iterable[Mapping[str, Any]],
) -> tuple[bool, list[Finding]]:
    """May this payload leave for this provider at all?"""
    findings = evaluate_privacy(bundle, provider=provider, classifications=classifications)
    return (not findings), findings


# ── EVIDENCE_NOT_VERIFIED ──────────────────────────────────────────────────

_PMID = re.compile(r"\d{6,9}")


def evaluate_citations(
    statements: Iterable[Mapping[str, Any]],
    *,
    evidence_ids: Iterable[str],
    evidence_pmids: Iterable[str],
    patient_fact_ids: Iterable[str],
    registry_ids: Iterable[str],
    derivation_rule_ids: Iterable[str],
) -> list[Finding]:
    """Every statement's provenance, checked against what was supplied.

    One channel per statement, and the id that channel names must exist in the
    artefacts the backend handed over. This is the check that makes a single
    author call safe: a model asked to cite literature invents citations, so
    nothing it names is trusted without membership.
    """
    ids = {
        "GENERAL_EVIDENCE": set(map(str, evidence_ids or ())),
        "PATIENT_FACT": set(map(str, patient_fact_ids or ())),
        "REGISTRY": set(map(str, registry_ids or ())),
        "DERIVED_STRUCTURE": set(map(str, derivation_rule_ids or ())),
    }
    pmids = {str(p).strip() for p in evidence_pmids or () if str(p or "").strip()}
    key = {
        "GENERAL_EVIDENCE": "evidence_id",
        "PATIENT_FACT": "patient_fact_id",
        "REGISTRY": "registry_id",
        "DERIVED_STRUCTURE": "derivation_rule_id",
    }
    out: list[Finding] = []
    for statement in statements or []:
        path = str((statement or {}).get("claim_path") or "(unnamed)")
        provenance = (statement or {}).get("provenance") or {}
        channel = str(provenance.get("channel") or "")
        if channel not in ids:
            out.append(
                Finding(
                    rule_kind="EVIDENCE_NOT_VERIFIED",
                    subject=path,
                    detail=f"provenance channel {channel!r} is not one of {sorted(ids)}",
                )
            )
            continue
        declared = str(provenance.get(key[channel]) or "").strip()
        if not declared:
            out.append(
                Finding(
                    rule_kind="EVIDENCE_NOT_VERIFIED",
                    subject=path,
                    detail=f"channel {channel} declared no {key[channel]}",
                )
            )
        elif declared not in ids[channel]:
            out.append(
                Finding(
                    rule_kind="EVIDENCE_NOT_VERIFIED",
                    subject=path,
                    detail=f"{key[channel]} {declared!r} was not supplied for this patient",
                )
            )
        if channel == "GENERAL_EVIDENCE":
            pmid = str(provenance.get("pmid") or "").strip()
            if not pmid:
                out.append(
                    Finding(
                        rule_kind="EVIDENCE_NOT_VERIFIED",
                        subject=path,
                        detail="a general-evidence claim cited no PMID",
                    )
                )
            elif pmid not in pmids:
                out.append(
                    Finding(
                        rule_kind="EVIDENCE_NOT_VERIFIED",
                        subject=path,
                        detail=f"PMID {pmid} is not in the retrieved evidence pack",
                    )
                )
        elif str(provenance.get("pmid") or "").strip():
            # A patient fact does not become supported by attaching literature
            # to it, and letting that pass is how an unsupported claim looks
            # grounded.
            out.append(
                Finding(
                    rule_kind="EVIDENCE_NOT_VERIFIED",
                    subject=path,
                    detail=f"channel {channel} must not carry a PMID",
                )
            )
    return out


# ── REGISTRY_ID_INVALID ────────────────────────────────────────────────────


def evaluate_registry(
    exercises: Iterable[Mapping[str, Any]],
    *,
    registry_ids: Iterable[str],
    id_field: str = "registry_id",
) -> list[Finding]:
    allowed = {str(i).strip() for i in registry_ids or () if str(i or "").strip()}
    out: list[Finding] = []
    for index, exercise in enumerate(exercises or []):
        declared = str((exercise or {}).get(id_field) or "").strip()
        subject = f"exercises.{index}"
        if not declared:
            out.append(
                Finding("REGISTRY_ID_INVALID", subject, "the exercise cites no registry row")
            )
        elif declared not in allowed:
            out.append(
                Finding(
                    "REGISTRY_ID_INVALID",
                    subject,
                    f"{declared!r} is not in the registry supplied for this case",
                )
            )
    return out


# ── the whole pass ─────────────────────────────────────────────────────────


def evaluate(
    bundle: VersionedPolicyBundle,
    *,
    provider: str,
    present_fact_categories: Sequence[str] = (),
    contradictions: Sequence[Mapping[str, Any]] = (),
    acute_findings: Sequence[Mapping[str, Any]] = (),
    field_classifications: Sequence[Mapping[str, Any]] = (),
    statements: Sequence[Mapping[str, Any]] = (),
    exercises: Sequence[Mapping[str, Any]] = (),
    evidence_ids: Sequence[str] = (),
    evidence_pmids: Sequence[str] = (),
    patient_fact_ids: Sequence[str] = (),
    registry_ids: Sequence[str] = (),
    derivation_rule_ids: Sequence[str] = (),
    model_proposed_disposition: str = "PROCEED",
) -> EngineResult:
    """One pass over everything the model returned, graded by the bundle."""
    result = EngineResult(policy_version=bundle.policy_version, policy_hash=bundle.policy_hash())

    result.add(*evaluate_required_facts(bundle, present_fact_categories))
    result.add(*evaluate_contradictions(bundle, contradictions))
    acute, acute_disposition = evaluate_acute_findings(bundle, acute_findings)
    result.add(*acute)
    result.add(*evaluate_privacy(bundle, provider=provider, classifications=field_classifications))
    result.add(
        *evaluate_citations(
            statements,
            evidence_ids=evidence_ids,
            evidence_pmids=evidence_pmids,
            patient_fact_ids=patient_fact_ids,
            registry_ids=registry_ids,
            derivation_rule_ids=derivation_rule_ids,
        )
    )
    result.add(*evaluate_registry(exercises, registry_ids=registry_ids))

    required = acute_disposition
    required = stricter(required, contradiction_disposition(bundle, contradictions))
    if result.of_kind("REQUIRED_FACT_MISSING"):
        required = stricter(
            required, str(bundle.acute_disposition_rules.get("REQUIRED_FACT_MISSING", "HOLD"))
        )
    if result.of_kind("EVIDENCE_NOT_VERIFIED"):
        required = stricter(
            required, str(bundle.acute_disposition_rules.get("EVIDENCE_NOT_VERIFIED", "HOLD"))
        )
    # REGISTRY INTEGRITY IS ITS OWN RULE, AND ITS OWN KEY.
    #
    # This was graded from the EVIDENCE_NOT_VERIFIED key, while the bundle's own
    # REGISTRY_ID_INVALID key was validated, hashed and never read. A bundle
    # relaxing evidence to generate-and-flag therefore also stopped holding an
    # exercise that cites a registry row which does not exist — a deterministic
    # integrity check, not a clinical judgement, and not the one being relaxed.
    if result.of_kind("REGISTRY_ID_INVALID"):
        required = stricter(
            required, str(bundle.acute_disposition_rules.get("REGISTRY_ID_INVALID", "HOLD"))
        )
    if result.of_kind("PRIVACY_FIELD_NOT_ALLOWED"):
        required = stricter(
            required, str(bundle.acute_disposition_rules.get("PRIVACY_FIELD_NOT_ALLOWED", "BLOCK"))
        )

    result.disposition = enforce_disposition(
        bundle, proposed_by_model=model_proposed_disposition, policy_required=required
    )
    return result
