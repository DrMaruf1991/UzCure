"""Synthetic labels test arithmetic, never certify a clinical recommendation."""
import pytest


def inputs():
    labels = {'case-1': {'relevance': {'A': 3, 'B': 1}, 'contraindicated_ids': ['X']}}
    rows = []
    for variant in ('before', 'after'):
        for language in ('en', 'ru', 'uz', 'uz-cyrl'):
            rows.append(dict(case_id='case-1', language=language, variant=variant,
                case_sha256=language + '-identical-input', registry_version='fixture-v1',
                ranked_ids=['A', 'B'] if variant == 'after' else ['X', 'A'],
                delivered_ids=['A'] if variant == 'after' else ['X'],
                latency_ms=10, input_tokens=0, output_tokens=0, provider_requests=0,
                external_evidence_requests=0, evidence_cache_hit=False, external_reason=None,
                error=None))
    return labels, rows


def test_paired_ranking_metrics_and_safety_are_separate():
    from ops.three_call.retrieval_benchmark import evaluate
    labels, rows = inputs()
    report = evaluate(labels, rows)
    before = report['variants']['before']['en']
    after = report['variants']['after']['en']
    assert before['recall_at_20'] == .5
    assert after['recall_at_20'] == 1
    assert after['precision_at_5'] == .4
    assert after['ndcg_at_20'] == 1
    assert before['contraindicated_deliveries'] == 1
    assert after['contraindicated_deliveries'] == 0
    assert report['clinical_certification'] == 'not established by this evaluator'


@pytest.mark.parametrize('change', ['missing_language', 'changed_case', 'different_registry', 'duplicate', 'unjustified_external'])
def test_benchmark_cannot_hide_unpaired_or_unaccounted_work(change):
    from ops.three_call.retrieval_benchmark import evaluate
    labels, rows = inputs()
    if change == 'missing_language': rows.pop()
    elif change == 'changed_case': rows[-1]['case_sha256'] = 'changed'
    elif change == 'different_registry': rows[-1]['registry_version'] = 'other'
    elif change == 'duplicate': rows.append(dict(rows[0]))
    else: rows[-1]['external_evidence_requests'] = 1
    with pytest.raises(ValueError): evaluate(labels, rows)


def test_no_relevance_label_is_not_perfect_recall():
    from ops.three_call.retrieval_benchmark import evaluate
    labels, rows = inputs()
    labels['case-1']['relevance'] = {}
    report = evaluate(labels, rows)
    assert report['variants']['after']['en']['recall_at_20'] is None
    assert report['variants']['after']['en']['unscored_relevance_cases'] == 1


def test_unmeasured_cost_and_unlabelled_necessity_stay_unknown():
    from ops.three_call.retrieval_benchmark import evaluate
    labels, rows = inputs()
    result = evaluate(labels, rows)['variants']['after']['en']
    assert result['estimated_cost_usd'] is None
    assert result['unnecessary_external_case_rate'] is None
    labels['case-1']['external_evidence_needed'] = False
    for row in rows:
        row.update(estimated_cost_usd=.1, external_evidence_requests=1, external_reason='fixture-gap')
    result = evaluate(labels, rows)['variants']['after']['en']
    assert result['estimated_cost_usd'] == .1
    assert result['unnecessary_external_case_rate'] == 1
