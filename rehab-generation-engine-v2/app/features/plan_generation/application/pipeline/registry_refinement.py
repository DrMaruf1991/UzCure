"""One checkpointed internal re-search of an author's refined gap query.

Identity/rank are discovery facts, never a clinical fit decision. Under the
three-call contract nothing re-asks the author about a newly found row (the
gap continuation is retired): the search's receipts are recorded, a need it
could not complete is withheld and disclosed, and only what AUTHOR wrote in
its one call is verified.
"""
from __future__ import annotations

import asyncio
import hashlib
from typing import Any

from app.core.phi_deid import deidentify
from app.features.plan_generation.application.dispatch_budget import generation_seconds_remaining, stage_seconds_available
from app.features.plan_generation.application.pipeline.registry_binding import registry_display_name

REFINEMENT_CONTRACT = "bounded-internal-gap-refinement/1"


async def refine_registry_gaps(*, repo, gaps, by_need, candidates, language, initial_audit,
                               deadline=None, known_identifiers=(), top_k=5, condition_keywords=()):
    needs = {str(n['need_id']): n for n in by_need}
    receipts: list[dict[str, Any]] = []
    blocked: dict[str, str] = {}
    searches = []
    for gap in gaps:
        nid = str(gap['need_id'])
        need = needs[nid]
        query = ' '.join(str(gap.get('external_query', {}).get('search_intervention') or '').split())
        original = ' '.join(str(need.get('query') or '').split())
        receipt = {'need_id': nid, 'contract': REFINEMENT_CONTRACT,
                   'query_sha256': hashlib.sha256(query.encode()).hexdigest(), 'new_registry_ids': []}
        receipts.append(receipt)
        if not query or query == original:
            receipt['state'] = 'UNCHANGED_QUERY'
            original_route = next((r.get('lookup_route') for r in initial_audit.get('per_need') or []
                                   if r.get('need_id') == nid), None)
            receipt.update(lookup_route=original_route, vector_state=initial_audit.get('vector_state'))
            if (original_route not in {'exact_id', 'exact_maintained_identity'}
                    and initial_audit.get('vector_state') not in {'searched', 'not_needed_exact_identity'}):
                blocked[nid] = 'internal_search_incomplete'
            continue
        if len(query) > 300 or deidentify(query, known_identifiers=known_identifiers) != query:
            receipt['state'] = 'NOT_SEARCHED_QUERY_REJECTED'
            blocked[nid] = 'internal_refinement_query_rejected'
            continue
        searches.append({**{k: v for k, v in need.items() if k != 'candidates'}, 'query': query})
        receipt['state'] = 'NOT_SEARCHED'
    if not searches:
        return [], receipts, blocked
    lookup = getattr(repo, 'registry_by_need', None)
    remaining = generation_seconds_remaining(deadline)
    window = 5.0 if remaining is None else min(5.0, stage_seconds_available('gap_evidence_retrieval', remaining))
    if not callable(lookup) or window <= 0:
        for need in searches:
            blocked[need['need_id']] = 'internal_refinement_unavailable'
        return [], receipts, blocked
    try:
        # REG-1: the re-search orders its offer by the same patient conditions.
        found = await asyncio.wait_for(lookup(needs=searches, plan_language=language, top_k=top_k,
                                              condition_keywords=list(condition_keywords)), window)
    except Exception as exc:  # availability is not evidence of absence; cancellation propagates
        for receipt in receipts:
            if receipt['state'] == 'NOT_SEARCHED':
                receipt.update(state='UNAVAILABLE', failure_type=type(exc).__name__)
                blocked[receipt['need_id']] = 'internal_refinement_unavailable'
        return [], receipts, blocked
    audit = dict(found.get('audit') or {})
    rows = {str(row.exercise_id): row for row in found.get('exercises') or []
            if registry_display_name(row, language) is not None}
    existing_rows = {str(row.exercise_id) for row in candidates}
    offers = []
    for index, result in enumerate(found.get('needs') or []):
        nid = str(result['need_id'])
        need = needs[nid]
        receipt = next(r for r in receipts if r['need_id'] == nid)
        per_need = next((r for r in audit.get('per_need', []) if r.get('need_id') == nid),
                        (audit.get('per_need') or [{}])[index] if index < len(audit.get('per_need') or []) else {})
        offered = {str(c.get('exercise_id')) for c in need.get('candidates') or []}
        exact = per_need.get('lookup_route') in {'exact_id', 'exact_maintained_identity'}
        reconsidered = [str(c['exercise_id']) for c in result.get('candidates') or []
                        if exact and str(c.get('exercise_id')) in rows and str(c.get('exercise_id')) in offered]
        # FIT-1: an identity route now offers ranked alternatives too, so a row
        # the author was already offered is never "new", whatever the route.
        new = [dict(c) for c in result.get('candidates') or []
               if str(c.get('exercise_id')) in rows and str(c.get('exercise_id')) not in offered]
        receipt.update(state='RECONSIDERATION_REQUIRED' if reconsidered else 'NEW_CANDIDATES' if new else 'NO_NEW_CANDIDATES',
                       lookup_route=per_need.get('lookup_route'), vector_state=audit.get('vector_state'),
                       checkpoint_replay=bool(audit.get('checkpoint_replay')),
                       new_registry_ids=[str(c['exercise_id']) for c in new if str(c['exercise_id']) not in offered],
                       previously_rejected_registry_ids=reconsidered)
        if new:
            offers.append({**need, 'candidates': new, 'refined_query': result.get('query')})
            need['candidates'] = [*(need.get('candidates') or []), *(c for c in new if str(c['exercise_id']) not in offered)]
            for c in new:
                identifier = str(c['exercise_id'])
                if identifier not in existing_rows:
                    candidates.append(rows[identifier])
                    existing_rows.add(identifier)
        elif (per_need.get('lookup_route') not in {'exact_id', 'exact_maintained_identity'}
              and audit.get('vector_state') != 'searched'):
            blocked[nid] = 'internal_search_incomplete'
        else:
            receipt['external_basis'] = ('previous_candidates_clinically_rejected_no_new_offer' if offered
                                         else 'complete_search_no_new_candidate')
        if not new and any(str(c.get('exercise_id')) not in rows for c in result.get('candidates') or []):
            blocked[nid] = 'internal_refinement_rows_unavailable'
            receipt.pop('external_basis', None)
    for receipt in receipts:
        if receipt['state'] == 'NOT_SEARCHED':
            blocked[receipt['need_id']] = 'internal_refinement_receipt_missing'
    return offers, receipts, blocked
