"""Retrieval receipts never replace patient-specific fit or source coverage."""
from copy import deepcopy

import pytest

from app.features.plan_generation.application.pipeline.registry_refinement import refine_registry_gaps
from app.features.plan_generation.infrastructure.candidate_checkpoint import CheckpointExerciseRepo
from tests.bench.fixtures import bench_pool


def inputs():
    return dict(gaps=[{'need_id': 'need-a', 'external_query': {'search_intervention': 'stored alias'}}],
        by_need=[{'need_id': 'need-a', 'query': 'original question', 'origin_ids': ['case_history'],
                  'restrictions': [{'kind': 'position', 'text': 'seated', 'origin_ids': ['case_history']}],
                  'candidates': []}], candidates=[], language='en', initial_audit={'vector_state': 'searched'})


class Repo:
    def __init__(self, *, state='searched', route='semantic', empty=False):
        self.state, self.route, self.empty = state, route, empty
        self.calls = []
    async def registry_by_need(self, **kwargs):
        self.calls.append(deepcopy(kwargs))
        row = bench_pool(1)[0]
        return {'needs': [{**n, 'candidates': [] if self.empty else [{'exercise_id': row.exercise_id, 'rank': 1}]}
                          for n in kwargs['needs']], 'exercises': [] if self.empty else [row],
                'audit': {'vector_state': self.state, 'per_need': [
                    {'need_id': n['need_id'], 'lookup_route': self.route} for n in kwargs['needs']]}}


@pytest.mark.parametrize('state', ['not_configured', 'searched_partial', 'unavailable:ConnectionError'])
async def test_partial_or_unavailable_search_cannot_authorize_external_absence(state):
    repo = Repo(state=state, empty=True)
    offers, receipts, blocked = await refine_registry_gaps(repo=repo, **inputs())
    assert not offers and blocked == {'need-a': 'internal_search_incomplete'}
    assert receipts[0]['vector_state'] == state


async def test_own_exact_query_is_not_marked_incomplete_by_another_needs_partial_vector_index():
    args = inputs()
    args['gaps'][0]['external_query']['search_intervention'] = 'original question'
    args['initial_audit'] = {'vector_state': 'searched_partial', 'per_need': [
        {'need_id': 'need-a', 'lookup_route': 'exact_maintained_identity'}]}
    repo = Repo()
    offers, receipts, blocked = await refine_registry_gaps(repo=repo, **args)
    assert not repo.calls and not offers and not blocked
    assert receipts[0]['lookup_route'] == 'exact_maintained_identity'


async def test_missing_loaded_registry_row_is_not_proof_of_absence():
    repo = Repo(route='exact_maintained_identity')
    lookup = repo.registry_by_need
    async def missing_row(**kwargs):
        found = await lookup(**kwargs)
        return {**found, 'exercises': []}
    repo.registry_by_need = missing_row
    offers, receipts, blocked = await refine_registry_gaps(repo=repo, **inputs())
    assert not offers and blocked == {'need-a': 'internal_refinement_rows_unavailable'}
    assert 'external_basis' not in receipts[0]


async def test_complete_search_with_no_new_offer_allows_the_genuine_gap_path():
    offers, receipts, blocked = await refine_registry_gaps(repo=Repo(empty=True), **inputs())
    assert not offers and not blocked
    assert receipts[0]['external_basis'] == 'complete_search_no_new_candidate'


async def test_previously_offered_semantic_match_is_not_silently_reoffered_as_new():
    args = inputs()
    args['by_need'][0]['candidates'] = [{'exercise_id': bench_pool(1)[0].exercise_id, 'rank': 1}]
    offers, _, blocked = await refine_registry_gaps(repo=Repo(), **args)
    assert not offers and not blocked


async def test_exact_alias_reconsideration_retains_original_restrictions_and_rejection_identity():
    """REWRITTEN for FIT-1: an identity route offers ranked alternatives, so a row the author
    was already offered and declined is never re-offered as new (it was before, because the
    identity route offered that row alone - staging hip chair_transfer). The rejection
    identity and the need's restrictions are kept."""
    args = inputs()
    identifier = bench_pool(1)[0].exercise_id
    args['by_need'][0]['candidates'] = [{'exercise_id': identifier, 'rank': 1}]
    restrictions = deepcopy(args['by_need'][0]['restrictions'])
    offers, receipts, blocked = await refine_registry_gaps(repo=Repo(route='exact_maintained_identity'), **args)
    assert not blocked and not offers
    assert args['by_need'][0]['restrictions'] == restrictions
    assert receipts[0]['state'] == 'RECONSIDERATION_REQUIRED'
    assert receipts[0]['previously_rejected_registry_ids'] == [identifier]
    assert receipts[0]['new_registry_ids'] == []
    assert len(args['by_need'][0]['candidates']) == 1


async def test_checkpoint_replay_reuses_refinement_without_losing_need_restrictions():
    class Checkpoint:
        def __init__(self): self.rows = {}
        async def read(self, key): return deepcopy(self.rows.get(key))
        async def write(self, key, value): self.rows[key] = deepcopy(value)
    inner = Repo(route='exact_maintained_identity')
    repo = CheckpointExerciseRepo(inner, Checkpoint())
    first = await refine_registry_gaps(repo=repo, **inputs())
    second = await refine_registry_gaps(repo=repo, **inputs())
    assert len(inner.calls) == 1
    assert first[0] == second[0]
    assert second[1][0]['checkpoint_replay'] is True
    assert inner.calls[0]['needs'][0]['restrictions'] == inputs()['by_need'][0]['restrictions']


async def test_one_registry_identity_can_serve_separate_needs_without_merging_restrictions():
    args = inputs()
    other = deepcopy(args['by_need'][0])
    other.update(need_id='need-b', restrictions=[{'kind': 'position', 'text': 'standing', 'origin_ids': ['case_history']}])
    args['by_need'].append(other)
    args['gaps'].append({'need_id': 'need-b', 'external_query': {'search_intervention': 'second stored alias'}})
    offers, _, blocked = await refine_registry_gaps(repo=Repo(route='exact_maintained_identity'), **args)
    assert not blocked and len(args['candidates']) == 1 and len(offers) == 2
    assert offers[0]['restrictions'] != offers[1]['restrictions']


async def test_explicit_person_identifier_is_never_embedded_by_refinement():
    args = inputs()
    args['gaps'][0]['external_query']['search_intervention'] = 'John Smith walking'
    repo = Repo()
    offers, _, blocked = await refine_registry_gaps(repo=repo, known_identifiers=['John Smith'], **args)
    assert not repo.calls and not offers and blocked == {'need-a': 'internal_refinement_query_rejected'}


def test_same_canonical_identity_deduplicates_assets_without_merging_asset_types_or_locales():
    from dataclasses import replace
    from app.features.plan_generation.application.registry_assets import missing_registry_assets, AssetRequest
    row = replace(bench_pool(1)[0], instructions={'en': 'Stored instruction'}, has_verified_video=False,
                  video_url=None, video_review_candidate_url=None)
    plan = {'phases': [{'exercises': [
        {'exercise_id': row.exercise_id, 'need_id': 'a', 'name': 'First synonym'},
        {'exercise_id': row.exercise_id, 'need_id': 'b', 'name': 'Second synonym'},
    ]}]}
    # REWRITTEN for V2 (staging: 12 of 24 refused reviewed videos reached no gap): a video is missing only when its final binding is not deliverable, so the media stage passes bind_media's ledger.
    ledger = [{'claim_path': f'phases.0.exercises.{i}', 'registry_id': row.exercise_id, 'media_state': 'DOCTOR_MAY_ADD'}
              for i in range(2)]
    requests = missing_registry_assets(plan, {row.exercise_id: row}, media_bindings=ledger)
    assert len(requests) == 4  # three actually absent instruction locales plus one video
    assert all(r['query'] == row.canonical_name and len(r['paths']) == 2 for r in requests)
    assert len({AssetRequest(r['asset_type'], r['registry_id'], r['query'], r['language']).request_id
                for r in requests}) == 4


def test_the_refinement_contract_invalidates_reuse_and_the_retired_gap_contract_is_frozen(monkeypatch):
    """The internal refinement's contract still binds checkpoints and reuse. The
    retired gap continuation (N1) is no longer code anyone can change: its last
    prompt and schemas are frozen hash input, so their digest never moves."""
    import hashlib
    import json

    from app.features.plan_generation.application.pipeline import registry_refinement
    from app.features.plan_generation.infrastructure import candidate_checkpoint

    baseline = candidate_checkpoint.candidate_contract_hash()
    with monkeypatch.context() as context:
        context.setattr(registry_refinement, 'REFINEMENT_CONTRACT', registry_refinement.REFINEMENT_CONTRACT + '-changed')
        assert candidate_checkpoint.candidate_contract_hash() != baseline
    assert candidate_checkpoint.candidate_contract_hash() == baseline
    retired = candidate_checkpoint._retired_contract_hash_inputs()
    assert set(retired) == {'AUTHOR_GAP_CONTINUATION_PROMPT', 'effective_gap_contracts'}
    raw = json.dumps(retired, sort_keys=True, ensure_ascii=False, separators=(',', ':'))
    assert hashlib.sha256(raw.encode()).hexdigest() == (
        '93ea447075720af1a3f2c0a24015f1526369da14bafcbc984de892ad9649fcac')
