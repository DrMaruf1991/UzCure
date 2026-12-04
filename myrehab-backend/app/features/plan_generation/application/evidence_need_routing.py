"""Typed evidence intent, not a clinical confidence score or support verdict.

Assessment declares the need; retrieval cannot repair a missing patient fact,
missing registry asset, or technical fault. Independent verification still owns
whether any authored clinical claim is supported.
"""
NEED_STATES = (
    'SUPPORTED', 'PATIENT_FACT_MISSING', 'INTERNAL_ASSET_GAP',
    'CLINICAL_EVIDENCE_GAP', 'CONFLICTING_SUPPORT', 'TECHNICAL_FAILURE',
)


def route_needs(queries):
    records, searches, disclosures = [], [], []
    identifiers = set()
    for query in queries:
        state = query.get('need_state')
        identifier = query.get('query_id')
        if state not in NEED_STATES or not identifier or identifier in identifiers:
            raise ValueError('Evidence needs require unique identities and explicit valid states')
        identifiers.add(identifier)
        reason = str(query.get('reason') or '').strip()
        if not reason:
            raise ValueError('Evidence needs require a source-bound explanation')
        external = state == 'CLINICAL_EVIDENCE_GAP' and query.get('status') == 'REQUIRED'
        records.append({'query_id': identifier, 'declared_state': state,
                        'external_search': external, 'required': query.get('status') == 'REQUIRED', 'reason': reason,
                        'origin_ids': list(query.get('origin_ids') or [])})
        if external:
            searches.append(query)
        elif state in {'PATIENT_FACT_MISSING', 'INTERNAL_ASSET_GAP', 'CONFLICTING_SUPPORT'}:
            disclosures.append({'source_kind': 'retrieval_need_' + state.lower(),
                                'source_text': reason})
    return searches, records, disclosures
