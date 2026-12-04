"""Do not discard clinical observations sharing a quote with an identifier."""
import json

from tests.bench import candidate_hooks
from tests.unit.test_authoritative_sources_survive_selective_assessment import BASE, run_requests


def test_quarantined_name_does_not_erase_adjacent_clinical_measurement():
    private_name = "Synthetic Identitymarker"
    clinical_quote = f"{private_name} weighs 36 kg."
    hooks = dict(candidate_hooks.HOOKS)

    def assess(request, value):
        value = candidate_hooks.assess(request, value)
        value["field_classifications"].append({"field": "name", "classification": "DIRECT_IDENTIFIER"})
        value["facts"].append({
            "field": "name", "category": "identifier", "value": private_name,
            "source_id": "case_history", "source_quote": clinical_quote,
            "presence": "present", "temporality": "current", "certainty": "confirmed",
            "reporter": "unknown", "laterality": "unknown",
        })
        return value

    hooks["assess_patient_context"] = assess
    outcome, requests = run_requests(text=BASE + clinical_quote, hooks=hooks)
    assert outcome.disposition == "PROCEED", outcome.findings
    for name in ("author_grounded_rehabilitation_plan", "verify_complete_artifact"):
        request = requests[name]
        context = request.get("shared_context", request)
        assert "weighs 36 kg" in context["original_sources"]["case_history"]
        assert private_name not in json.dumps(request)
