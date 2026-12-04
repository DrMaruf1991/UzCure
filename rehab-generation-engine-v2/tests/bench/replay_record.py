"""Read one complete forensic record of a real, paid generation.

WHAT THESE FILES ARE. Each holds every provider call one production job made:
the request that was sent, the answer the model returned, the tokens, the cached
tokens, the reasoning tokens, the latency and the cost. The answers are REAL
model output — real clinical interpretations, real claim graphs, real verdicts,
real correction rounds. Nothing here calls a provider; the money was spent weeks
ago and this reads what it bought.

WHY THIS MODULE EXISTS SEPARATELY FROM THE ADAPTER. Loading is a statement of
FACT about the record; projecting it into the candidate's schemas is a
JUDGEMENT about what corresponds to what. Keeping them apart is what lets the
adapter's losses be listed honestly in `replay_adapter.MAPPING`: everything this
file exposes is in the record verbatim, so anything the adapter cannot carry
across is visibly the adapter's loss and not a gap in the evidence.

THE RECORDS ARE PHI AND MUST NEVER ENTER THE REPOSITORY. This module takes a
directory path and reads it; it ships no fixture, has no default path inside the
tree, and writes nothing. The durable copy lives outside any git worktree.

THE SHAPE OF A RUN, read off the recorded call sequence:

    complexity_profile → clinical_interpretation → registry_targeting →
    exercise_suitability → evidence_query_translation → claim_grounding →
    claim_verification × N  →  claim_evidence_query → claim_grounding_correction
                           →  claim_verification × M → plan_generation

`claim_grounding_correction` splits verification into rounds, and the correction
REQUEST is the incumbent stating, in its own recorded words, which claim paths
its gate rejected (`prior_attempt_feedback.unsupported_paths`) and which its
server removed outright (`server_removed_claim_paths`). That recorded statement
is what `replay_incumbent_gate` is checked against.
"""

from __future__ import annotations

import glob
import json
import os
import re
from collections import Counter
from dataclasses import dataclass, field
from typing import Any

# Stage names as the incumbent recorded them.
STAGE_INTERPRETATION = "clinical_interpretation"
STAGE_GROUNDING = "claim_grounding"
STAGE_VERIFICATION = "claim_verification"
STAGE_CORRECTION = "claim_grounding_correction"
STAGE_PLAN = "plan_generation"
STAGE_REGISTRY = "registry_targeting"
STAGE_SUITABILITY = "exercise_suitability"

# The language the run was asked to write in, as the incumbent spells it. The
# candidate's own enum spells two of them differently; `replay_adapter` does
# that translation and records it as a mapping rather than doing it here.
_LANGUAGE_FROM_PROMPT = re.compile(r"PATIENT_LANGUAGE:\s*([A-Za-z-]+)")


@dataclass
class VerificationRound:
    """One adjudication pass: the claims sent, and the three verdict channels.

    The incumbent's verifier answers in three separate lists and a claim's real
    fate is a union across them. They are kept apart here because collapsing
    them is exactly the judgement the adapter has to make and be judged on.
    """

    index: int
    calls: int
    claims: list[dict[str, Any]] = field(default_factory=list)
    verdicts: list[dict[str, Any]] = field(default_factory=list)
    case_verdicts: list[dict[str, Any]] = field(default_factory=list)
    derived_verdicts: list[dict[str, Any]] = field(default_factory=list)

    def claim_texts(self) -> dict[str, str]:
        return {str(c.get("claim_path")): str(c.get("claim_text") or "") for c in self.claims}

    def declared_support(self) -> dict[str, dict[str, Any]]:
        return {
            str(c.get("claim_path")): dict(c.get("author_declared_support") or {})
            for c in self.claims
        }


@dataclass
class ReplayRecord:
    """One real generation, as recorded, with nothing projected or inferred."""

    job: str
    path: str
    language: str
    case_text: str
    evidence: list[dict[str, Any]]
    required_facts: list[dict[str, Any]]
    interpretation: dict[str, Any] | None
    registry_targeting: dict[str, Any] | None
    grounding: dict[str, Any] | None
    # The exercise ids the incumbent's suitability stage affirmed. The offered
    # pool itself is stored as a Python repr rather than JSON, so only this
    # subset is recoverable — which costs nothing, because no recorded claim
    # cites a registry id.
    suitable_exercise_ids: tuple[str, ...]
    rounds: list[VerificationRound]
    correction_request: dict[str, Any] | None
    correction_response: dict[str, Any] | None
    plan_generation: dict[str, Any] | None
    stage_counts: Counter
    physical_calls: int
    cost_usd: float
    truncated_stages: list[str]

    @property
    def reached_plan(self) -> bool:
        """Did the real run reach the stage that writes the delivered phases?

        Two of the eight did not, and that is a measured outcome of the
        incumbent rather than a gap in the record.
        """
        return self.plan_generation is not None

    @property
    def correction_reason(self) -> str | None:
        if not self.correction_request:
            return None
        return str((self.correction_request.get("prior_attempt_feedback") or {}).get("reason") or "")

    @property
    def recorded_unsupported_paths(self) -> list[str]:
        """The incumbent's OWN recorded list of the paths its gate rejected."""
        if not self.correction_request:
            return []
        feedback = self.correction_request.get("prior_attempt_feedback") or {}
        return [str(p) for p in (feedback.get("unsupported_paths") or [])]

    @property
    def recorded_unsupported_reasons(self) -> dict[str, list[str]]:
        if not self.correction_request:
            return {}
        feedback = self.correction_request.get("prior_attempt_feedback") or {}
        reasons = feedback.get("unsupported_reasons") or {}
        if not isinstance(reasons, dict):
            return {}
        return {str(k): [str(v) for v in (value or [])] for k, value in reasons.items()}

    @property
    def server_removed_paths(self) -> list[str]:
        if not self.correction_request:
            return []
        return [str(p) for p in (self.correction_request.get("server_removed_claim_paths") or [])]

    @property
    def allowed_pmids(self) -> set[str]:
        """PMIDs the server actually retrieved WITH a passage.

        A title-only row cannot support a claim, and the incumbent's own gate
        applies exactly this filter, so the replay uses the same set rather than
        a looser one.
        """
        return {
            str(row.get("pmid") or "").strip()
            for row in self.evidence
            if str(row.get("pmid") or "").strip() and str(row.get("passage") or "").strip()
        }


def _load_user_message(call: dict[str, Any]) -> dict[str, Any] | None:
    message = (call.get("request_json") or {}).get("user_message")
    if not isinstance(message, str) or not message.lstrip().startswith("{"):
        return None
    try:
        parsed = json.loads(message)
    except (ValueError, TypeError):
        return None
    return parsed if isinstance(parsed, dict) else None


def _shared_context(call: dict[str, Any]) -> dict[str, Any] | None:
    """The verification request's second system block, which carries the pack.

    The evidence pack, the de-identified case and the server's required-fact
    table all travel there, which is why one verification call is enough to
    reconstruct everything the candidate needs to run.
    """
    request = call.get("request_json") or {}
    # Since 2026-09-05 the shared context travels in the user message beside
    # the claims (so the system prefix stays cacheable); older records carried
    # it as a "SHARED_CONTEXT:" system block.
    try:
        user = json.loads(str(request.get("user_message") or "") or "{}")
    except (ValueError, TypeError):
        user = {}
    if isinstance(user, dict) and isinstance(user.get("shared_context"), dict):
        return user["shared_context"]
    for block in request.get("system") or []:
        text = str((block or {}).get("text") or "")
        if "SHARED_CONTEXT:" not in text:
            continue
        try:
            return json.loads(text.split("SHARED_CONTEXT:", 1)[1])
        except (ValueError, TypeError):
            return None
    return None


def load_record(path: str) -> ReplayRecord:
    raw = json.load(open(path, encoding="utf-8"))
    calls = sorted(
        raw.get("calls") or [],
        key=lambda call: (int(call.get("attempt_no") or 1), int(call.get("call_index") or 0)),
    )
    by_stage: dict[str, list[dict[str, Any]]] = {}
    for call in calls:
        by_stage.setdefault(str(call.get("stage") or ""), []).append(call)

    interpretation_calls = by_stage.get(STAGE_INTERPRETATION) or []
    interpretation = interpretation_calls[0].get("response_json") if interpretation_calls else None

    # The language is stated in the interpretation prompt itself, so it survives
    # even in a run that died before it authored anything.
    language = ""
    for call in interpretation_calls:
        found = _LANGUAGE_FROM_PROMPT.search(
            str((call.get("request_json") or {}).get("user_message") or "")
        )
        if found:
            language = found.group(1).strip()
            break
    if not language:
        for call in calls:
            payload = _load_user_message(call) or {}
            for key in ("output_language", "target_language", "language"):
                if payload.get(key):
                    language = str(payload[key])
                    break
            if language:
                break

    correction_calls = by_stage.get(STAGE_CORRECTION) or []
    correction_request = _load_user_message(correction_calls[0]) if correction_calls else None
    correction_response = correction_calls[0].get("response_json") if correction_calls else None
    correction_index = int(correction_calls[0].get("call_index") or 0) if correction_calls else None

    evidence: list[dict[str, Any]] = []
    required_facts: list[dict[str, Any]] = []
    case_text = ""
    rounds: list[VerificationRound] = []
    current: VerificationRound | None = None
    previous_round_index: int | None = None
    for call in by_stage.get(STAGE_VERIFICATION) or []:
        index = int(call.get("call_index") or 0)
        # A correction splits verification in two: everything before it judged
        # the first authored graph, everything after judged the corrected one.
        round_index = 1 if correction_index is None or index < correction_index else 2
        if current is None or round_index != previous_round_index:
            current = VerificationRound(index=round_index, calls=0)
            rounds.append(current)
            previous_round_index = round_index
        current.calls += 1
        payload = _load_user_message(call) or {}
        current.claims.extend(payload.get("claims") or [])
        response = call.get("response_json") or {}
        current.verdicts.extend(response.get("verdicts") or [])
        current.case_verdicts.extend(response.get("patient_context_verdicts") or [])
        current.derived_verdicts.extend(response.get("derived_structure_verdicts") or [])
        shared = _shared_context(call)
        if shared and not evidence:
            evidence = list(shared.get("evidence") or [])
            required_facts = list(shared.get("required_clinical_facts") or [])
            case_text = str(shared.get("patient_context") or "")

    if not case_text and correction_request:
        case_text = str(correction_request.get("patient_context") or "")
    if not evidence and correction_request:
        evidence = list(correction_request.get("evidence") or [])
    if not required_facts and correction_request:
        required_facts = list(correction_request.get("required_clinical_facts") or [])
    if not case_text and interpretation_calls:
        case_text = str((interpretation_calls[0].get("request_json") or {}).get("user_message") or "")

    grounding_calls = by_stage.get(STAGE_GROUNDING) or []
    plan_calls = by_stage.get(STAGE_PLAN) or []
    registry_calls = by_stage.get(STAGE_REGISTRY) or []
    suitability_calls = by_stage.get(STAGE_SUITABILITY) or []
    suitable_ids: tuple[str, ...] = ()
    if suitability_calls:
        response = suitability_calls[0].get("response_json")
        if isinstance(response, dict):
            suitable_ids = tuple(
                str(value) for value in (response.get("suitable_exercise_ids") or [])
            )

    return ReplayRecord(
        job=os.path.basename(path).replace(".json", ""),
        path=path,
        language=language or "unknown",
        case_text=case_text,
        evidence=evidence,
        required_facts=required_facts,
        interpretation=interpretation if isinstance(interpretation, dict) else None,
        registry_targeting=(
            registry_calls[0].get("response_json")
            if registry_calls and isinstance(registry_calls[0].get("response_json"), dict)
            else None
        ),
        grounding=(
            grounding_calls[0].get("response_json")
            if grounding_calls and isinstance(grounding_calls[0].get("response_json"), dict)
            else None
        ),
        suitable_exercise_ids=suitable_ids,
        rounds=rounds,
        correction_request=correction_request,
        correction_response=correction_response if isinstance(correction_response, dict) else None,
        plan_generation=(
            plan_calls[0].get("response_json")
            if plan_calls and isinstance(plan_calls[0].get("response_json"), dict)
            else None
        ),
        stage_counts=Counter(str(call.get("stage") or "") for call in calls),
        physical_calls=len(calls),
        cost_usd=sum(float(call.get("estimated_cost_usd") or 0.0) for call in calls),
        truncated_stages=[
            str(call.get("stage") or "")
            for call in calls
            if str(call.get("outcome") or "") != "completed"
        ],
    )


def load_records(directory: str) -> list[ReplayRecord]:
    return [
        load_record(path) for path in sorted(glob.glob(os.path.join(directory, "*.json")))
    ]
