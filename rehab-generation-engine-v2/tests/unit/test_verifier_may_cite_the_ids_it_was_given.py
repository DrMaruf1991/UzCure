"""The verifier may cite any id it was handed; only an id nobody supplied is invented.

Production job cedd73ec (2026-09-05, the owner's own test, build 100cf692):
layer 3 judged the plan correct on every clinical dimension it checked and
cited the patient fact ids, record source ids and registry ids it had been
given. The server's membership rule knew only PubMed ids from the evidence
pack, flipped 36 SUPPORTED verdicts to UNSUPPORTED with
SOURCE_ID_NOT_RETRIEVED, pruned every exercise as "uncovered", and held a
plan that had passed verification.
"""
from __future__ import annotations

import json

from tests.bench import candidate_hooks as h
from tests.unit.test_codex_candidate_findings_wave2_2026_09_05 import run


def _verify_citing(kind):
    def verify(req, value):
        value = h.verify(req, value)
        shared = json.loads(req.user_message)["shared_context"]
        if kind == "fact":
            ids = [f.get("fact_id") for f in shared.get("accepted_facts") or [] if f.get("fact_id")]
        elif kind == "source":
            ids = [f.get("source_id") for f in shared.get("accepted_facts") or [] if f.get("source_id")]
        else:
            ids = [r.get("registry_id") for r in shared.get("registry_candidates") or [] if r.get("registry_id")]
        assert ids, f"the verifier was not shown any {kind} ids"
        claims = {c["claim_path"]: c for c in json.loads(req.user_message)["claims"]}
        for row in value["verdicts"]:
            disclosure = claims[row["claim_path"]].get("disclosure_source")
            # Source-localization questions cite their immutable source ID;
            # clinical claims continue testing every supplied ID channel.
            row["source_ids"] = [disclosure["disclosure_id"]] if disclosure else ids[:1]
        return value

    return verify


def test_a_verdict_citing_a_fact_id_stays_supported():
    o, _ = run(verify=_verify_citing("fact"))
    assert o.disposition == "PROCEED", (o.failure, list(o.withheld_reasons.items())[:3])
    assert all(v["verdict"] == "SUPPORTED" for v in o.artifact["verdicts"])
    assert all("SOURCE_ID_NOT_RETRIEVED" not in (v.get("reason_codes") or []) for v in o.artifact["verdicts"])


def test_a_verdict_citing_the_records_source_id_stays_supported():
    o, _ = run(verify=_verify_citing("source"))
    assert o.disposition == "PROCEED", (o.failure, list(o.withheld_reasons.items())[:3])


def test_a_verdict_citing_an_offered_registry_id_stays_supported():
    o, _ = run(verify=_verify_citing("registry"))
    assert o.disposition == "PROCEED", (o.failure, list(o.withheld_reasons.items())[:3])


def test_an_id_nobody_supplied_is_still_refused():
    def verify(req, value):
        value = h.verify(req, value)
        for row in value["verdicts"]:
            row["source_ids"] = ["NEVER-SUPPLIED-ANYWHERE"]
        return value

    outcome, _ = run(verify=verify)
    # One delivery path (R-W7-1): an unverifiable verdict is no pass. Every leaf it covered is withheld or under a
    # doctor gate, and the persisted outcome is never "completed".
    from app.features.plan_generation.application.candidate_runner import to_generation_outcome
    from app.features.plan_generation.application.generation_outcome import COMPLETED_FOUR_LANGUAGE, generation_outcome
    from app.features.plan_generation.jobs.worker import _outcome_to_result
    from tests.never_fail_support import assert_every_verifier_refusal_withholds

    assert_every_verifier_refusal_withholds(outcome.artifact, "NEVER-SUPPLIED-ANYWHERE")
    result = _outcome_to_result(to_generation_outcome(outcome, "en"))
    assert generation_outcome("succeeded", result) != COMPLETED_FOUR_LANGUAGE
