"""Late registry refinement preserves identity and never invents clinical fit."""
import asyncio
from dataclasses import replace
import pytest

from tests.unit import test_orchestrator_registry_first_end_to_end as fixture
from tests.unit.test_orchestrator_registry_first_end_to_end import _ledger_schema  # noqa: F401


@pytest.mark.parametrize('author_keeps_external,already_offered,verifier_refuses', [
    (True, False, False), (False, False, False), (True, True, False), (False, True, False), (True, False, True),
])
def test_late_maintained_alias_is_resolved_without_an_extra_author_or_external_search(monkeypatch, author_keeps_external, already_offered, verifier_refuses):
    original_registry = fixture._registry
    original_hooks = fixture._hooks
    proof = {}

    def registry():
        rows, search_rows = original_registry()
        return rows, [replace(row, aliases=(("chair rise", "heel lift", "seated knee straighten", "step ascent", "ankle motion", "thigh setting")[i],))
                      for i, row in enumerate(search_rows)]

    def hooks(**flags):
        result, state = original_hooks(**flags)
        original_author = result["author_grounded_rehabilitation_plan"]
        original_assess = result['assess_patient_context']
        original_verify = result['verify_complete_artifact']

        def assess(request, value):
            value = original_assess(request, value)
            value['retrieval_needs'][1]['restrictions'] = [{'kind': 'equipment', 'text': 'walking with a frame',
                                                          'origin_ids': ['case_history']}]
            return value

        def author(request, value):
            value = original_author(request, value)
            rows, search_rows = registry()
            offered = set(state["offered"]["n-water"])
            unseen = next(row for row in search_rows if (row.exercise_id in offered) == already_offered)
            query = unseen.aliases[0]
            proof.update(query=query, registry_id=unseen.exercise_id)
            decision = value["need_decisions"][1]
            decision["external_query"]["search_intervention"] = query
            decision["external_query"]["intervention"] = query
            if not author_keeps_external:
                value["plan"]["phases"][0]["exercises"] = [
                    row for row in value["plan"]["phases"][0]["exercises"]
                    if row.get("need_id") != "n-water" or row.get("exercise_id")
                ]
            return value

        def verify(request, value):
            value = original_verify(request, value)
            if verifier_refuses:
                for row in value['verdicts']:
                    if row['claim_path'] == 'phases.0.exercises.1':
                        proof['verifier_refused'] = True
                        row.update(verdict='NOT_APPLICABLE', repairable=False, reason_codes=['NEED_MISMATCH'])
            return value

        result["author_grounded_rehabilitation_plan"] = author
        result['assess_patient_context'] = assess
        result['verify_complete_artifact'] = verify
        return result, state

    monkeypatch.setattr(fixture, "_registry", registry)
    monkeypatch.setattr(fixture, "_hooks", hooks)
    outcome, provider, repo, state, ledger = fixture._run("refined-" + str(author_keeps_external) + str(already_offered) + str(verifier_refuses), gap=True)
    assert outcome.artifact is not None
    assert outcome.disposition == "PROCEED", outcome.findings[-1]
    searches_during_generation = list(repo.searched)
    # Control: the actual retrieval service resolves this maintained identity,
    # without claiming that identity alone establishes suitability for the case.
    resolved = asyncio.run(repo.registry_by_need(
        needs=[{"need_id": "n-water", "query": proof["query"], "origin_ids": ["case_history"]}],
        plan_language="en", top_k=5,
    ))
    assert resolved["needs"][0]["candidates"][0]["exercise_id"] == proof["registry_id"]
    assert resolved["audit"]["per_need"][0]["lookup_route"] == "exact_maintained_identity"
    assert any(any(need["query"] == proof["query"] for need in batch)
               for batch in searches_during_generation), (
        "Author's refined maintained alias was dispatched externally without an internal retry",
        {'query': proof['query'], 'external_transport_called': any(proof['query'] in i for _, i in fixture._PubMedTransport.searches),
         'stages': fixture._stages(provider)},
    )
    assert not any(proof["query"] in intervention for _, intervention in fixture._PubMedTransport.searches)
    assert len(ledger) == 3 and fixture._stages(provider).count('author_gap_continuation') == 0
    delivered = outcome.artifact['plan']['phases'][0]['exercises']
    selected = [e for e in delivered if e.get('need_id') == 'n-water']
    # A maintained identity discovered after Author is not a clinical decision
    # and cannot silently replace its already authored, independently checked plan.
    assert not any(e.get('exercise_id') == proof['registry_id'] for e in selected)
    assert outcome.artifact['registry_refinement'] == outcome.registry_targeting['internal_refinement']
    if author_keeps_external and not verifier_refuses:
        assert selected and selected[0].get('exercise_id') is None
        assert selected[0]['evidence_pmids'] == [fixture.GAP_PMID]
    elif not author_keeps_external:
        # REWRITTEN for FIT-2 (staging 100cedf4 phone_communication, 092c21f0 chair_transfer):
        # this used to require "no_supported_external_exercise" although the re-search had just
        # found library rows for the need. Rows the author never saw now reach the doctor and the
        # need is never reported as having no library fit; a row it already declined is not re-offered.
        assert not selected
        # FIT-2 (E5) precedes the EXT receipt (E4): rows the internal re-search found are the reason.
        [row] = [r for r in outcome.registry_targeting['gaps_withheld'] if r['need_id'] == 'n-water']
        assert row['reason'] == 'internal_rows_found_after_authoring', row
        if already_offered:
            assert proof['registry_id'] not in row['registry_ids']
        else:
            assert proof['registry_id'] in row['registry_ids']
        finding = next(f for f in outcome.findings if f['kind'] == 'registry_gap_library_rows_found')
        assert finding['registry_ids'] == row['registry_ids']
    else:
        assert not selected
        assert proof.get('verifier_refused') is True
        assert 'phases.0.exercises.1' in outcome.withheld_paths
