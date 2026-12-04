"""Bind existing patient-source identifier fields to this request's authority."""

from copy import deepcopy
from typing import Any, Sequence

from .llm_functions import PATIENT_CONTEXT_ASSESSMENT_SCHEMA


def assessment_schema(source_ids: Sequence[str], *, allow_no_external_queries: bool = False, explicit_need_states: bool = False) -> dict[str, Any]:
    """Constrain identifiers, without translating or guessing a source mapping.

    Empty legacy source universes retain the original schema: JSON Schema's
    empty enum is not a provider-supported contract. The existing post-response
    membership gate still rejects any invented citation in that case. HOLD
    explanation provenance is separate and may cite the governed policy bundle.
    """
    schema = deepcopy(PATIENT_CONTEXT_ASSESSMENT_SCHEMA)
    # THE DISPATCHED SCHEMA REQUIRES WHAT THE PLAN IS BUILT FROM (staging 2026-10-17 15:11,
    # job 853398da): the contract rode in the prompt (schema-guided) and the model omitted
    # every optional key - no exercise need, no registry targeting, no safety-domain row -
    # so the registry was never searched and the plan had one exercise. "The strict wire
    # makes the model answer" held only for a grammar that requires every key. An empty
    # list is a stated answer; an absent key is not. The stored contract keeps recorded
    # answers valid; every new answer is graded against this schema.
    for key in ("retrieval_needs", "registry_targeting", "safety_domain_relevance"):
        if key not in schema["required"]:
            schema["required"].append(key)
    # ONE WAY TO NAME A TASK (candidate 33, 2026-10-17). The stored contract still carries
    # registry_targeting.functional_targets (RG-1: task phrases the server matched against
    # registry names on the legacy `pool_for` path). Per-need retrieval, which every current
    # assessment takes, never reads it (pipeline/sources.py `_registry_candidates`: state
    # "unobserved", scope "per_need_retrieval"), so a task the model wrote there instead of
    # as a retrieval need was silently lost while the prompt promised a match. The wire no
    # longer offers the field; a task is a retrieval need. Recorded answers stay valid.
    schema["properties"]["registry_targeting"]["properties"].pop("functional_targets", None)
    if allow_no_external_queries:
        schema["properties"]["evidence_queries"]["minItems"] = 0
    if explicit_need_states:
        from .evidence_need_routing import ASSESSABLE_NEED_STATES
        item = schema["properties"]["evidence_queries"]["items"]
        item["properties"]["need_state"] = {"type": "string", "enum": list(ASSESSABLE_NEED_STATES)}
        item["required"].append("need_state")
        item["properties"]["origin_ids"]["minItems"] = 1
    ids = list(dict.fromkeys(source_ids))
    if not ids:
        return schema
    props = schema["properties"]
    contradictions = props["data_quality"]["properties"]["contradictions"]["items"]["properties"]
    fields = [
        props["facts"]["items"]["properties"]["source_id"],
        props["acute_findings"]["items"]["properties"]["source_ids"]["items"],
        props["evidence_queries"]["items"]["properties"]["origin_ids"]["items"],
        props["retrieval_needs"]["items"]["properties"]["origin_ids"]["items"],
        props["retrieval_needs"]["items"]["properties"]["restrictions"]["items"]["properties"]["origin_ids"]["items"],
        props["retrieval_needs"]["items"]["properties"]["task_components"]["items"]["properties"]["origin_ids"]["items"],
        props["safety_domain_relevance"]["items"]["properties"]["origin_ids"]["items"],
        contradictions["first_source_id"],
        contradictions["second_source_id"],
        props["source_languages"]["items"]["properties"]["source_id"],
    ]
    unbound = deepcopy(schema)
    for field in fields:
        field["enum"] = list(ids)
    # FIVE ENUMS OF EVERY SOURCE ID (ledger A02-R1): 200 sources are 1,000
    # values before the schema's own enums, past the provider's strict-schema
    # limit, and the request is refused. The verifier's contract already
    # measured these limits; the assessment uses the same measurement and,
    # past any limit, sends the unbound schema. The post-response membership
    # gate still refuses every invented citation, as for an empty universe.
    from .verifier_source_contract import _schema_limits

    if _schema_limits(schema)[2] is not None:
        return unbound
    return schema
