"""Offline paired evaluation. Reads measurements; never generates plans or calls APIs.

Labels are external clinical inputs, not inferred from historical model selections.
This evaluator verifies arithmetic and pairing, not the truth of supplied labels.
"""
from __future__ import annotations

import argparse
from collections import defaultdict
import json
import math
from pathlib import Path
from statistics import mean

LANGUAGES = frozenset({'en', 'ru', 'uz', 'uz-cyrl'})
COUNTERS = ('input_tokens', 'output_tokens', 'provider_requests', 'external_evidence_requests')


def percentile(values, fraction):
    ordered = sorted(values)
    if not ordered:
        return None
    position = (len(ordered) - 1) * fraction
    lower = math.floor(position)
    upper = math.ceil(position)
    return ordered[lower] + (ordered[upper] - ordered[lower]) * (position - lower)


def _average(values):
    present = [v for v in values if v is not None]
    return mean(present) if present else None


def _score(label, row):
    relevance = label['relevance']
    if not isinstance(relevance, dict) or any(type(v) is not int or not 1 <= v <= 3 for v in relevance.values()):
        raise ValueError('Relevance grades must be integer 1..3; absent IDs have grade zero')
    ranked = row['ranked_ids']
    relevant = set(relevance)
    gain = lambda ids: sum((2 ** relevance.get(identifier, 0) - 1) / math.log2(i + 2) for i, identifier in enumerate(ids))
    ideal = gain(sorted(relevant, key=lambda identifier: relevance[identifier], reverse=True)[:20])
    return {
        'recall_at_20': len(set(ranked[:20]) & relevant) / len(relevant) if relevant else None,
        'precision_at_5': len(set(ranked[:5]) & relevant) / 5 if relevant else None,
        'ndcg_at_20': gain(ranked[:20]) / ideal if ideal else None,
        'contraindicated_deliveries': len(set(row['delivered_ids']) & set(label.get('contraindicated_ids', []))),
    }


def evaluate(labels, rows):
    if not labels or not rows:
        raise ValueError('Labels and measured runs are required')
    indexed = {}
    for row in rows:
        key = (row['variant'], row['case_id'], row['language'])
        if key in indexed:
            raise ValueError('Duplicate variant/case/language measurement')
        if row['language'] not in LANGUAGES or row['case_id'] not in labels:
            raise ValueError('Unknown language or unlabelled case')
        for field in ('ranked_ids', 'delivered_ids'):
            ids = row[field]
            if not isinstance(ids, list) or any(not isinstance(v, str) or not v for v in ids) or len(ids) != len(set(ids)):
                raise ValueError('Exercise identities must be unique, nonempty strings')
        for field in COUNTERS:
            if type(row[field]) is not int or row[field] < 0:
                raise ValueError('Request/token counts must be explicit nonnegative integers')
        if type(row['latency_ms']) not in (int, float) or not math.isfinite(row['latency_ms']) or row['latency_ms'] < 0:
            raise ValueError('Latency must be finite and nonnegative')
        if row['external_evidence_requests'] and not row.get('external_reason'):
            raise ValueError('External retrieval requires a recorded reason')
        if type(row['evidence_cache_hit']) is not bool or 'error' not in row:
            raise ValueError('Cache outcome and failure state must be explicit')
        if not row.get('case_sha256') or not row.get('registry_version'):
            raise ValueError('Input identity and registry version are required')
        indexed[key] = row
    variants = sorted({key[0] for key in indexed})
    expected = {(case, language) for case in labels for language in LANGUAGES}
    if len(variants) < 2:
        raise ValueError('At least two paired variants are required')
    for variant in variants:
        if {(case, language) for v, case, language in indexed if v == variant} != expected:
            raise ValueError('Every variant must include every labelled case in all four languages')
    for case, language in expected:
        inputs = {(indexed[v, case, language]['case_sha256'], indexed[v, case, language]['registry_version']) for v in variants}
        if len(inputs) != 1:
            raise ValueError('A paired comparison requires identical case input and registry version')
    grouped = defaultdict(list)
    for (variant, case, language), row in indexed.items():
        grouped[variant, language].append((row, _score(labels[case], row)))
    result = {'clinical_certification': 'not established by this evaluator',
              'scope': 'paired supplied measurements; no API calls', 'cases': len(labels), 'variants': {}}
    for (variant, language), group in sorted(grouped.items()):
        measured = [row for row, _ in group]
        scores = [score for _, score in group]
        latency = [row['latency_ms'] for row in measured]
        summary = {name: _average([s[name] for s in scores]) for name in ('recall_at_20', 'precision_at_5', 'ndcg_at_20')}
        summary.update({
            'cases': len(group), 'failed_cases': sum(bool(row['error']) for row in measured),
            'unscored_relevance_cases': sum(s['recall_at_20'] is None for s in scores),
            'contraindicated_deliveries': sum(s['contraindicated_deliveries'] for s in scores),
            'latency_ms': {f'p{int(p * 100)}': percentile(latency, p) for p in (.5, .95, .99)},
            'cache_hit_rate': mean(row['evidence_cache_hit'] for row in measured),
            'external_fallback_frequency': mean(row['external_evidence_requests'] > 0 for row in measured),
            'external_reasons': sorted({row['external_reason'] for row in measured if row.get('external_reason')}),
            **{field: sum(row[field] for row in measured) for field in COUNTERS},
        })
        labelled_external = [row for row in measured if type(labels[row['case_id']].get('external_evidence_needed')) is bool]
        summary['unnecessary_external_case_rate'] = (
            mean(row['external_evidence_requests'] > 0 and not labels[row['case_id']]['external_evidence_needed'] for row in labelled_external)
            if labelled_external else None
        )
        summary['external_necessity_labelled_cases'] = len(labelled_external)
        costs = [row.get('estimated_cost_usd') for row in measured]
        if any(value is not None and (type(value) not in (int, float) or not math.isfinite(value) or value < 0) for value in costs):
            raise ValueError('Recorded costs must be finite and nonnegative')
        summary['estimated_cost_usd'] = sum(costs) if all(value is not None for value in costs) else None
        summary['missing_cost_measurements'] = sum(value is None for value in costs)
        result['variants'].setdefault(variant, {})[language] = summary
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--labels', type=Path, required=True)
    parser.add_argument('--runs', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    result = evaluate(json.loads(args.labels.read_text(encoding='utf-8')), json.loads(args.runs.read_text(encoding='utf-8')))
    args.output.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding='utf-8')


if __name__ == '__main__':
    main()
