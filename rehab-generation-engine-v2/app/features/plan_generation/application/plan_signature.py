"""The one plan body the evidence ledger signs and the delivery sign-off compares (C7-4).

`evidence_ledger.plan_hash` was SHA-256 over `GeneratedPlan.to_api_dict()` plus the
pack ids, written before the job result existed; `doctor_signoffs.plan_hash_at_signoff`
was SHA-256 over the plan row's whole `ai_raw_response` (the job result: the plan
plus `__meta`, `verdict`, `escalation_*`, `ai_disclosure`, with the name and the
diagnosis blanked and, for Uzbek Latin, every apostrophe rewritten). The two hashed
different objects, so they could never be equal, and "approved as generated" could
not be told from "approved after edits".

Both sides now hash the same projection of the same thing: the plan's own public
fields, as the doctor was offered them (`signed_plan_body` of the job result), with
the plan_metadata copies that are kept only encrypted on their own columns left out,
plus the ledger row's pack ids. An unedited approval reproduces the ledger hash; any
edit to a plan field does not.
"""

from __future__ import annotations

import hashlib
import json
from typing import Any, Mapping

from app.features.plan_generation.domain.entities import GeneratedPlan

# The plan's own public fields (`to_api_dict` keys). Anything else on a job result
# is a server envelope (`__meta`, verdict, escalation, disclosure), not the plan.
PLAN_BODY_KEYS: frozenset[str] = frozenset(GeneratedPlan.model_fields)

# plan_metadata keys whose value the plan row keeps only encrypted elsewhere
# (users.full_name; rehab_plans.diagnosis) and blanks in its plain JSON.
ENCRYPTED_ELSEWHERE: tuple[str, ...] = ("patient_name", "diagnosis_short")


def signed_plan_body(plan_like: Mapping[str, Any]) -> dict[str, Any]:
    """The comparable plan body of a plan dict or a job result."""
    body = {key: plan_like[key] for key in PLAN_BODY_KEYS if key in plan_like}
    meta = body.get("plan_metadata")
    if isinstance(meta, Mapping):
        body["plan_metadata"] = {
            key: value for key, value in meta.items() if key not in ENCRYPTED_ELSEWHERE
        }
    return body


def signed_object(plan_like: Mapping[str, Any], guideline_pack_ids: list[str]) -> dict[str, Any]:
    """What the ledger signs: the plan body and the evidence it rested on."""
    return {**signed_plan_body(plan_like), "guideline_pack_ids": list(guideline_pack_ids or [])}


def canonical_hash(value: Mapping[str, Any]) -> str:
    canonical = json.dumps(value, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()
