"""HMAC-signed audit row for every generated plan.

Records plan integrity hash + signature, the external evidence (PMIDs) that
grounded the plan, a drug-safety fact summary, and LLM token meta. For a
patient-linked plan this row is MANDATORY: the worker fails the job closed
(LedgerWriteError) if it cannot be committed, rather than surface an unauditable
plan. Only the patient-less (case-history-only) flow legitimately skips it.
"""

from __future__ import annotations

import hashlib
import hmac
import logging
import uuid
from typing import Any

from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.features.plan_generation.application.plan_signature import canonical_hash, signed_object
from app.features.plan_generation.application.ports import GenerationOutcome
from app.features.plan_generation.domain import GeneratePlanCommand
from app.models.evidence_ledger import EvidenceLedger

logger = logging.getLogger(__name__)


def build_grounding_summary(plan: Any) -> dict[str, Any]:
    """Summarise the evidence that GROUNDED this plan, for the ledger audit row.

    Two grounding kinds are recorded so the audit reflects REAL grounding:
      * PMID grounding — invented/registry-miss exercises, supplements, and
        medications cite retrieved PMIDs (PMID-gated + NCBI-verified before emit).
      * Guideline grounding — a registry-backed exercise is cited by its guideline
        source + GRADE (evidence_source/evidence_level), NOT a PMID. The ledger
        previously recorded ONLY PMIDs, so a plan built entirely from A/B-graded,
        guideline-cited registry exercises was ledgered as unique_pmid_count=0 /
        grounding_evidence=[] — falsely ungrounded. This records that provenance too.
    """
    grounding_evidence: list[dict[str, Any]] = []
    all_pmids: set[str] = set()
    guideline_grounded = 0
    for phase in plan.phases:
        for ex in phase.exercises:
            if ex.evidence_pmids:
                grounding_evidence.append(
                    {
                        "element": "exercise",
                        "ref": ex.exercise_id or ex.name,
                        "pmids": list(ex.evidence_pmids),
                    }
                )
                all_pmids.update(ex.evidence_pmids)
            elif getattr(ex, "evidence_source", ""):
                grounding_evidence.append(
                    {
                        "element": "exercise",
                        "ref": ex.exercise_id or ex.name,
                        "guideline": ex.evidence_source,
                        "grade": getattr(ex, "evidence_level", "") or None,
                    }
                )
                guideline_grounded += 1
    for sup in plan.diet_plan.supplements:
        if sup.evidence_pmids:
            grounding_evidence.append(
                {"element": "supplement", "ref": sup.name, "pmids": list(sup.evidence_pmids)}
            )
            all_pmids.update(sup.evidence_pmids)
    for med in plan.medication_schedule:
        if med.evidence_pmids:
            grounding_evidence.append(
                {"element": "medication", "ref": med.medication, "pmids": list(med.evidence_pmids)}
            )
            all_pmids.update(med.evidence_pmids)
    for claim in getattr(plan, "claim_provenance", None) or []:
        if not claim.evidence_pmids:
            continue
        grounding_evidence.append(
            {
                "element": "clinical_claim",
                "ref": claim.claim_path,
                # Bind the ledger row to the exact verified claim without
                # duplicating clinical prose into the summary.
                "claim_text_sha256": hashlib.sha256(claim.claim_text.encode("utf-8")).hexdigest(),
                "pmids": list(claim.evidence_pmids),
                "applicability": claim.applicability,
                "conflict_status": claim.conflict_status,
                "freshness_status": claim.freshness_status,
            }
        )
        all_pmids.update(claim.evidence_pmids)
    return {
        "grounding_evidence": grounding_evidence,
        "unique_pmid_count": len(all_pmids),
        "unique_pmids": sorted(all_pmids),
        "guideline_grounded_count": guideline_grounded,
    }


def _sign(plan_dict: dict[str, Any], key: str) -> tuple[str, str]:
    plan_hash = canonical_hash(plan_dict)
    signature = hmac.new(key.encode("utf-8"), plan_hash.encode("utf-8"), hashlib.sha256).hexdigest()
    return plan_hash, signature


def evidence_pack_ids(outcome: GenerationOutcome, grounding: dict[str, Any] | None = None) -> list[str]:
    """The source ids this plan's evidence pack held, for `guideline_pack_ids`.

    The three-layer artifact records the pack the verifier judged against
    (`evidence_pack`: evidence_id / pmid per retrieved passage). That is the
    provenance the ledger column exists for and it was hard-coded to [] on
    every row. A legacy outcome without an artifact falls back to the PMIDs
    the plan's own exercises cite (the grounding summary), so the column is
    never blank when the plan rests on something.
    """
    ids: list[str] = []
    artifact = getattr(outcome, "artifact", None)
    for item in (artifact or {}).get("evidence_pack") or []:
        if not isinstance(item, dict):
            continue
        value = str(item.get("evidence_id") or item.get("pmid") or "").strip()
        if value and value not in ids:
            ids.append(value)
    if not ids and grounding:
        ids = [str(p) for p in grounding.get("unique_pmids") or [] if str(p)]
    return ids


def recorded_model(authoring_model: str | None) -> str:
    """The model the ledger names: the one that authored, or "unknown" (LM-19).

    It used to fall back to PLAN_V2_MODEL, an env var naming a model no stage
    runs (claude-opus-4-8 beside gpt-5.6 calls), so a signed audit row could
    name a model that never ran. The per-call models are in
    plan_generation_calls; this column states only what is known.
    """
    return str(authoring_model or "").strip() or "unknown"


def write_ledger_entry(
    db: Session,
    *,
    cmd: GeneratePlanCommand,
    outcome: GenerationOutcome,
    review: dict[str, Any] | None = None,
) -> uuid.UUID | None:
    """Persist tamper-evident audit row on its own. Returns plan_id (UUID) or None when skipped.

    The worker does NOT use this: a generated plan's row commits in the job's own
    success transaction (job_repo.mark_succeeded(evidence_ledger=...)), so a success
    that does not commit leaves no row. Kept for callers that own no job.
    """
    entry = build_ledger_entry(cmd=cmd, outcome=outcome, review=review)
    if entry is None:
        return None
    db.add(entry)
    db.commit()
    return entry.plan_id


def build_ledger_entry(
    *,
    cmd: GeneratePlanCommand,
    outcome: GenerationOutcome,
    review: dict[str, Any] | None = None,
) -> EvidenceLedger | None:
    """The tamper-evident audit row for this plan, built and signed but NOT added
    to any session. None when skipped.

    ONE AUDIT ROW PER COMMITTED SUCCESS. The row used to be committed on its own,
    before the job's success write. Whenever that write then did not commit - the
    finalization overran the job's deadline (mark_succeeded expires the job
    instead), the claim was displaced, the process died, the database stayed
    away - the row stayed: a signed "plan generated, doctor review required"
    record of a plan no job holds, listed among the doctor's pending reviews
    (doctor_signoff_service.get_pending_reviews) forever, and a recovered attempt
    signed a second row for the same job. The caller hands this object to the
    success transaction; plan_id is assigned here so the job result can name it.

    Skipped when patient_id is None — the case-history-only flow never persists
    a patient row, so the FK target is missing.

    `review` is the job result the doctor is offered (worker._outcome_to_result).
    The signed body is its plan projection (plan_signature.signed_plan_body), the
    same one the delivery sign-off hashes, so an unedited approval reproduces
    plan_hash (C7-4). Without it, the plan as generated is projected.
    """
    if cmd.patient_id is None:
        return None

    settings = get_settings()

    plan_dict = review if review is not None else outcome.plan.to_api_dict()
    pubmed_queries = build_grounding_summary(outcome.plan)
    # THE PACK IS PART OF WHAT IS SIGNED. The hash covers the plan and the
    # evidence it rested on, so a row whose pack ids were edited no longer
    # verifies against its own plan_hash. Nothing recomputes plan_hash from a
    # bare plan body (verify_plan has no caller), so widening the signed
    # object changes no verifier.
    guideline_pack_ids = evidence_pack_ids(outcome, pubmed_queries)
    plan_hash, signature = _sign(
        signed_object(plan_dict, guideline_pack_ids),
        settings.MYREHAB_SIGNING_KEY_V1,
    )

    # Drug interactions come from evidence retrieved for this patient (no
    # interaction table exists, SAF-C). Record the interactions the plan surfaced
    # with the patient facts and evidence each one is bound to.
    plan_dis = outcome.plan.drug_interactions
    drug_verification = {
        "drug_interactions": [
            {"title": di.title, "severity": di.severity, "patient_fact_ids": list(di.patient_fact_ids),
             "evidence_ids": list(di.evidence_ids)}
            for di in plan_dis
        ],
    }
    safety_rules_fired = sorted(
        {f"DRUG:{di.title}:{di.severity}" for di in plan_dis if di.severity in ("Block", "Caution")}
    )
    exercise_ids_prescribed = [
        ex.exercise_id for phase in outcome.plan.phases for ex in phase.exercises if ex.exercise_id
    ]

    # EVERY EXTERNAL EVIDENCE GAP IS IN THE AUDIT ROW (owner order 2026-10-09):
    # which source could not be read, why, for which domain and items. The
    # medicines whose safety evidence was not read are `unresolved_drugs`.
    from app.features.plan_generation.application.evidence_gaps import ledger_view

    gaps = ledger_view(((getattr(outcome, "artifact", None) or {}).get("evidence_gaps")) or [])
    pubmed_queries = {**pubmed_queries, "evidence_gaps": gaps}
    unresolved_drugs = sorted({
        str(item) for gap in gaps if gap.get("affected_kind") == "medication"
        for item in gap.get("affected_items") or []
    }) or None
    review_reasons = sorted({
        f"EXTERNAL_EVIDENCE_GAP:{gap.get('reason')}:{gap.get('source')}:{gap.get('domain')}" for gap in gaps
    }) or None

    # Policy: every generated plan goes through explicit doctor review.
    # No auto-approve path exists. Flag is fixed in the ledger row so legacy
    # consumers (frontend evidence panel, pipeline_health_service) keep working.
    entry = EvidenceLedger(
        plan_id=uuid.uuid4(),
        patient_id=cmd.patient_id,
        # The job's clinic (DD-7): v946 requires new rows to carry it at INSERT.
        clinic_id=cmd.clinic_id,
        plan_version=1,
        guideline_pack_ids=guideline_pack_ids,
        safety_rules_fired=safety_rules_fired,
        drug_verification=drug_verification,
        exercise_ids_prescribed=exercise_ids_prescribed,
        llm_provider=outcome.llm_provider or "unknown",
        llm_model_version=recorded_model(outcome.llm_model),
        llm_tokens_used=outcome.llm_input_tokens + outcome.llm_output_tokens,
        llm_cost_usd=round(float(outcome.estimated_cost_usd), 4),
        is_fully_compliant=False,
        requires_doctor_review=True,
        doctor_review_reasons=review_reasons,
        unresolved_drugs=unresolved_drugs,
        plan_hash=plan_hash,
        ledger_signature=signature,
        signing_key_version=1,
        delivery_decision="REVIEW_REQUIRED",
        # Grounding evidence recorded durably in the audit row.
        pubmed_queries=pubmed_queries,
    )
    return entry
