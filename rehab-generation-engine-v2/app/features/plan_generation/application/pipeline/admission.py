"""CandidatePipeline's deterministic admission: identifier quarantine, the policy
gate and statement admission.

Moved from candidate_pipeline.py unchanged; CandidatePipeline inherits these methods.
"""

from __future__ import annotations

import re

from typing import Any, Mapping, Sequence

from app.features.plan_generation.domain.fact_categories import IDENTIFIER_CATEGORY
from app.features.plan_generation.application.llm_functions import PROVENANCE_CHANNELS
from app.features.plan_generation.application.ports import EvidenceArticle, RegistryExercise
from app.features.plan_generation.policy import engine as policy_engine
from app.features.plan_generation.application.pipeline.outcome import CandidateOutcome
from app.features.plan_generation.application.pipeline.assessment import (
    DISPATCHED_FIELDS,
    QUARANTINE_CLASSIFICATIONS,
)


class AdmissionMixin:
    """Deterministic admission: identifier quarantine, the policy gate, statement admission."""

    # ── the deterministic kernel ──────────────────────────────────────────

    def _quarantine_identifiers(
        self, assessment: dict[str, Any]
    ) -> tuple[dict[str, Any], list[str]]:
        """Withhold identifier-classified sub-fields from everything downstream.

        Rows naming a field the bundle dispatches (`DISPATCHED_FIELDS`) are left
        for the gate. Every other row whose effective classification is
        DIRECT_IDENTIFIER, PROHIBITED_FOR_PROVIDER or UNKNOWN_CLASSIFICATION
        names a field that must not travel: its facts are dropped and the row
        is removed from what the gate grades. The bundle's own classification
        of a named field wins over the model's, as everywhere else.
        """
        rows = list(assessment.get("field_classifications") or [])
        quarantined: list[str] = []
        kept_rows: list[dict[str, Any]] = []
        for row in rows:
            if not isinstance(row, dict):
                continue
            field = str(row.get("field") or "").strip()
            classification = str(row.get("classification") or "UNKNOWN_CLASSIFICATION")
            if field in self._policy.field_classification_map:
                classification = self._policy.field_classification_map[field]
            if (
                field
                and field not in DISPATCHED_FIELDS
                and classification in QUARANTINE_CLASSIFICATIONS
            ):
                quarantined.append(field)
                continue
            kept_rows.append(row)
        # An identifier fact (fact_categories.IDENTIFIER_CATEGORY) is withheld
        # whether or not any field row was quarantined: identifying the person
        # is never clinical content for a downstream provider. Before the
        # category was a code, a fact was dropped only when its free-text
        # category happened to equal a quarantined field's name.
        if not quarantined and not any(
            isinstance(fact, dict) and fact.get("category") == IDENTIFIER_CATEGORY
            for fact in assessment.get("facts") or []
        ):
            return assessment, []
        names = {q.lower() for q in quarantined} | {IDENTIFIER_CATEGORY}
        cleaned = dict(assessment)
        cleaned["field_classifications"] = kept_rows
        withheld_categories: set[str] = set()
        withheld_values: list[str] = []
        kept_facts = []
        for fact in assessment.get("facts") or []:
            # The privacy key is the fact's classified sub-field; a record fact
            # supplied without one is keyed by its category, as before.
            field = (
                str(fact.get("field") or fact.get("category") or "").strip().lower()
                if isinstance(fact, dict)
                else ""
            )
            category = str(fact.get("category") or "") if isinstance(fact, dict) else ""
            # The record names the quarantined field when one applies; the code
            # `identifier` only when the fact is withheld for its category alone.
            key = field if field in names else (IDENTIFIER_CATEGORY if category == IDENTIFIER_CATEGORY else field)
            if key in names:
                withheld_categories.add(key)
                value = fact.get("value")
                if isinstance(value, str) and value.strip():
                    withheld_values.append(value.strip())
                continue
            kept_facts.append(fact)
        cleaned["facts"] = kept_facts

        def strings(value: Any):
            if isinstance(value, str):
                yield value
            elif isinstance(value, Mapping):
                for nested in value.values():
                    yield from strings(nested)
            elif isinstance(value, (tuple, list)):
                for nested in value:
                    yield from strings(nested)

        # Literal token boundaries avoid treating a short identifier as a
        # substring of unrelated text. This is membership, not a clinical
        # redaction or reinterpretation; unchanged benign quarantine proceeds.
        remaining_text = list(strings(cleaned))
        echo = any(
            re.search(r"(?<!\w)" + re.escape(value) + r"(?!\w)", text, flags=re.IGNORECASE)
            for value in withheld_values
            for text in remaining_text
        )
        if echo:
            # NEVER-FAIL d6 (B2B): the echo is REDACTED from every string, then
            # re-scanned with the same membership test. The run goes on only
            # when no copy remains; otherwise the privacy stop stands. No value
            # leaves this method: only the count is recorded.
            from ..partial_delivery import echoes, redact_values

            cleaned, redactions = redact_values(cleaned, withheld_values)
            echo = echoes(cleaned, withheld_values)
            if not echo:
                cleaned["_quarantined_value_redactions"] = redactions
        cleaned["_quarantined_value_echo"] = echo
        # Only fields that actually had facts withheld are reported: the model
        # also classifies the bundle's own identifier names it never saw a
        # value for, and listing those told the doctor nothing (job 853edf65).
        return cleaned, sorted(withheld_categories)

    def _name_acute_signal_under_privacy_stop(
        self, outcome: CandidateOutcome, assessment: Mapping[str, Any]
    ) -> None:
        """A residual-identifier or unclassified-field stop ends the run before
        the gate grades layer 1's acute findings, and a privacy stop must never
        hide an acute-danger signal (R1). The policy grades them here; only the
        rule kind is recorded, no subject or detail, so no assessment content
        travels with the stop."""
        acute, _ = policy_engine.evaluate_acute_findings(
            self._policy, assessment.get("acute_findings") or []
        )
        if acute:
            outcome.findings.append({"rule_kind": "ACUTE_SIGNAL_PRESENT"})

    def _gate(self, assessment: dict[str, Any], source_ids: Sequence[str]):
        """Policy, privacy, membership and acute state — none of it in a model.

        The engine grades what the assessment returned against the versioned
        bundle and can only ever be STRICTER than what the model proposed.
        """
        return policy_engine.evaluate(
            self._policy,
            provider=self._provider,
            present_fact_categories=[
                str(fact.get("category") or "") for fact in (assessment.get("facts") or [])
            ],
            contradictions=(assessment.get("data_quality") or {}).get("contradictions") or [],
            acute_findings=assessment.get("acute_findings") or [],
            field_classifications=assessment.get("field_classifications") or [],
            model_proposed_disposition=str(assessment.get("proposed_disposition") or "HOLD"),
        )

    def _admit_statements(
        self,
        statements: list[dict[str, Any]],
        pack: list[EvidenceArticle],
        candidates: list[RegistryExercise],
        patient_fact_ids: set[str] | None = None,
    ) -> tuple[list[dict[str, Any]], list[tuple[str, str]], list[str]]:
        """Keep what cites something real; withhold what cites something invented.

        THE ONE CITATION AUTHORITY (ledger C8-4). A claim is refused here for
        what it cites, never for clinical content: an evidence id or PMID the
        server never retrieved, literature attached to a non-evidence channel,
        a registry id the registry does not have, or a fact id never supplied.
        Each is an invention.

        AN EXERCISE IS NEVER GROUNDED IN DERIVED STRUCTURE (SPEC-NO-INVENTED-
        EXERCISES). A statement at an exercise path that cites no source
        (DERIVED_STRUCTURE or no channel) was admitted as a "model-authored"
        exercise: support from model memory. It is withheld here
        (EXERCISE_NOT_GROUNDED). The exercise itself is judged at plan level:
        one outside the registry is kept only when it cites a RETRIEVED PMID
        (registry_orchestration.uncited_authored_exercises), never because the
        catalogue is a subset.
        """
        pmids = {item.pmid for item in pack}
        registry_ids = {item.exercise_id for item in candidates}
        kept: list[dict[str, Any]] = []
        withheld: list[tuple[str, str]] = []
        model_authored: list[str] = []
        for statement in statements:
            if not isinstance(statement, dict):
                continue
            path = str(statement.get("claim_path") or "")
            provenance = statement.get("provenance") or {}
            channel = str(provenance.get("channel") or "")
            if channel and channel not in PROVENANCE_CHANNELS:
                # A channel the contract does not know has no membership rule,
                # and "no rule" must never mean "admitted" (Codex finding 3).
                withheld.append((path, "PROVENANCE_CHANNEL_UNKNOWN"))
                continue
            if channel == "GENERAL_EVIDENCE":
                # EVERY alias cited must resolve, not the first non-empty one:
                # a real pmid used to mask an invented evidence_id (finding 4).
                cited_all = [
                    str(provenance.get(key) or "")
                    for key in ("pmid", "evidence_id")
                    if provenance.get(key)
                ]
                if not cited_all or any(value not in pmids for value in cited_all):
                    withheld.append((path, "EVIDENCE_NOT_VERIFIED"))
                    continue
            elif any(str(provenance.get(key) or "").strip() for key in ("pmid", "evidence_id")):
                # A patient fact, a registry row or a derivation does not become
                # supported by attaching literature to it; letting that pass is
                # how an unsupported claim looks grounded. This rule lived only
                # in the policy engine's citation check, which production never
                # fed (ledger C8-4); admission is the one authority that runs.
                withheld.append((path, "EVIDENCE_NOT_VERIFIED"))
                continue
            if channel == "REGISTRY":
                cited = str(provenance.get("registry_id") or "")
                if cited not in registry_ids:
                    withheld.append((path, "REGISTRY_ID_INVALID"))
                    continue
            elif channel == "PATIENT_FACT":
                cited = str(provenance.get("patient_fact_id") or "")
                if not cited:
                    withheld.append((path, "REQUIRED_FACT_MISSING"))
                    continue
                # Membership, not mere presence: a fact id the server never
                # supplied is exactly as invented as a PMID it never retrieved.
                if patient_fact_ids is not None and cited not in patient_fact_ids:
                    withheld.append((path, "PATIENT_FACT_ID_INVALID"))
                    continue
            elif channel == "CLINICIAN_FACT":
                # A clinician's fact is a record fact: it cites a source id
                # this run holds, or it is as invented as any other (finding 3).
                cited = str(provenance.get("clinician_fact_id") or "")
                if not cited or (patient_fact_ids is not None and cited not in patient_fact_ids):
                    withheld.append((path, "CLINICIAN_FACT_ID_INVALID"))
                    continue
            if str(statement.get("support_state") or "") == "UNSUPPORTED":
                # The author withheld it itself. That is the contract working.
                withheld.append((path, "AUTHOR_WITHHELD"))
                continue
            if channel in {"DERIVED_STRUCTURE", ""} and (
                path.startswith("exercises") or re.fullmatch(r"phases\.\d+\.exercises\.\d+", path)
            ):
                withheld.append((path, "EXERCISE_NOT_GROUNDED"))
                continue
            kept.append(statement)
        return kept, withheld, model_authored
