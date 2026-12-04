"""Typed evidence intent, not a clinical confidence score or support verdict.

Assessment declares the need; retrieval cannot repair a missing patient fact,
missing registry asset, or technical fault. Independent verification still owns
whether any authored clinical claim is supported.
"""
NEED_STATES = (
    'SUPPORTED', 'PATIENT_FACT_MISSING', 'INTERNAL_ASSET_GAP',
    'CLINICAL_EVIDENCE_GAP', 'CONFLICTING_SUPPORT', 'TECHNICAL_FAILURE',
)
# What Call 1 may declare (C1-2). The assessor reads the case text, the source
# ids and the registry vocabulary; nothing about this system's health reaches
# it, so it cannot observe a technical failure. Offering TECHNICAL_FAILURE let
# a model mislabel a need and end the whole job as a non-retryable
# LOCAL_RUNTIME_FAILURE. TECHNICAL_FAILURE stays a coverage state the SERVER
# assigns (unbound or invalid verification support, recommendation_coverage).
ASSESSABLE_NEED_STATES = tuple(state for state in NEED_STATES if state != 'TECHNICAL_FAILURE')

# The server's own statement of what a disclosed state means for the record,
# used only when the assessor gave no explanation. Data provenance, never a
# clinical statement: it names which kind of source is missing, not what the
# missing value should be.
_STATE_STATEMENTS = {
    'PATIENT_FACT_MISSING': 'a patient fact this question needs is not stated in the case',
    'INTERNAL_ASSET_GAP': 'the exercise registry holds no asset for this need',
    'CONFLICTING_SUPPORT': 'the case sources conflict on this need',
}


def _need_signature(query):
    """What makes two declared needs the SAME need: state, priority and search."""
    from .pipeline.assessment import retrieval_group_key

    return (query.get('need_state'), query.get('status'), query.get('need_id'), retrieval_group_key(query))


def _subject(query):
    return ' — '.join(
        text for text in (str(query.get(key) or '').strip() for key in ('condition', 'intervention')) if text
    )


def _fact_links_by_need(needs):
    """Only an unambiguous declared need identity may name a case fact.

    Keep raw IDs as well as canonical task-component IDs. Normalization can
    suffix a repeated exercise need, but cannot tell which original need an
    assessor's unsuffixed question meant. A care need can reuse that ID too.
    """
    from .pipeline.registry_orchestration import care_needs, retrieval_needs

    declared = [need for need in needs if isinstance(need, dict)]
    assessment = {'retrieval_needs': declared}
    normalized = [*retrieval_needs(assessment), *care_needs(assessment)]
    links, ambiguous = {}, set()
    for need in [*declared, *normalized]:
        identifier = str(need.get('need_id') or '').strip()
        facts = list(dict.fromkeys(str(f) for f in need.get('fact_ids') or [] if str(f or '').strip()))
        if not identifier:
            continue
        if identifier in links and set(links[identifier]) != set(facts):
            ambiguous.add(identifier)
        else:
            links.setdefault(identifier, facts)
    for need in normalized:
        if str(need.get('parent_need_id') or '') in ambiguous:
            ambiguous.add(str(need.get('need_id') or ''))
    return {identifier: [] if identifier in ambiguous else facts for identifier, facts in links.items()}


def route_needs(queries, always_search=frozenset(), drop_invalid=False, *, needs=()):
    """Route Call 1's declared needs. Generate broadly, warn precisely.

    `always_search`: the query ids of the one question per safety domain Call 1
    marked relevant (safety_domains.plan_safety_domains). Owner spec
    2026-10-04: those are searched whatever their status or need state; their
    declared state is still recorded and still disclosed.

    Returns (candidate_searches, records, disclosures).

    * Only a CLINICAL_EVIDENCE_GAP is a candidate for an external search. Every
      one is returned, REQUIRED or not, so the policy filter downstream (HX
      L-23, `minimum_evidence`: only REQUIRED gaps are searched) both drops and
      DISCLOSES the supplementary ones (`supplementary_searches_not_requested`).
      Dropping them here hid them from that disclosure (C1-4).
    * Structural slips of the assessor never stop a paid job (C1-3): an
      identical repeated need is one need; a query_id reused for a different
      need gets a server-assigned identity, recorded next to the assessor's;
      a whitespace-only reason is recorded as not stated, and a disclosure
      that needs words is carried by the server's own statement.
    * An unknown state or a missing identity is still a malformed answer.
    """
    # origin_ids cite source documents, not facts. Keep the explicit need ->
    # fact relationship alongside the question so a reader never guesses it
    # from a document shared by several unrelated facts.
    facts_by_need = _fact_links_by_need(needs)
    records, searches, disclosures = [], [], []
    signatures = {}
    for query in queries:
        state = query.get('need_state')
        assessor_id = str(query.get('query_id') or '').strip()
        need_id = str(query.get('need_id') or '').strip()
        fact_links = ({'need_id': need_id, 'fact_ids': list(facts_by_need.get(need_id) or [])}
                      if need_id else {})
        if state not in ASSESSABLE_NEED_STATES or not assessor_id:
            if not drop_invalid:
                raise ValueError('Evidence needs require an identity and an explicit valid state')
            # NEVER-FAIL d8 (B2B): this question is not searched; the rest are.
            records.append({'query_id': assessor_id, 'declared_state': state, 'external_search': False,
                            'required': query.get('status') == 'REQUIRED', 'invalid': True,
                            'reason': '', 'reason_stated': False,
                            'origin_ids': list(query.get('origin_ids') or []), **fact_links})
            continue
        signature = _need_signature(query)
        identifier = assessor_id
        if assessor_id in signatures:
            if signatures[assessor_id] == signature:
                continue
            ordinal = 2
            while f'{assessor_id}~{ordinal}' in signatures:
                ordinal += 1
            identifier = f'{assessor_id}~{ordinal}'
            query = {**query, 'query_id': identifier}
        signatures[identifier] = signature
        reason = str(query.get('reason') or '').strip()
        required = query.get('status') == 'REQUIRED'
        safety = identifier in always_search or assessor_id in always_search
        external = (state == 'CLINICAL_EVIDENCE_GAP' and required) or safety
        record = {'query_id': identifier, 'declared_state': state,
                  'external_search': external, 'required': required, 'reason': reason,
                  'reason_stated': bool(reason),
                  'origin_ids': list(query.get('origin_ids') or []), **fact_links}
        if identifier != assessor_id:
            record['assessor_query_id'] = assessor_id
        if safety:
            record['safety_domain'] = query.get('safety_domain')
        records.append(record)
        if state == 'CLINICAL_EVIDENCE_GAP' or safety:
            searches.append(query)
        if state in _STATE_STATEMENTS:
            text = reason
            if not text:
                subject = _subject(query)
                text = (f'{subject}: ' if subject else '') + _STATE_STATEMENTS[state] + '.'
            disclosures.append({'source_kind': 'retrieval_need_' + state.lower(),
                                'source_text': text})
    return searches, records, disclosures
