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
    if allow_no_external_queries:
        schema["properties"]["evidence_queries"]["minItems"] = 0
    if explicit_need_states:
        from .evidence_need_routing import NEED_STATES
        item = schema["properties"]["evidence_queries"]["items"]
        item["properties"]["need_state"] = {"type": "string", "enum": list(NEED_STATES)}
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
        contradictions["first_source_id"],
        contradictions["second_source_id"],
    ]
    for field in fields:
        field["enum"] = list(ids)
    return schema
