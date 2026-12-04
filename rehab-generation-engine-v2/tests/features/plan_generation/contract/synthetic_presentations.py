"""Explicit synthetic presentation evidence for non-localization contracts.

These markers are not translations and are never clinical acceptance evidence.
Missing/stale/incorrect-language tests must not call this helper.
"""
from copy import deepcopy

from app.features.plan_generation.application.plan_presentations import (
    LANGUAGES, _authored_texts, content_revision, empty_presentations, make_master,
)


def current_presentations(result: dict, requested: str = 'en', not_ready: str | None = None) -> dict:
    """`not_ready`: one locale left UNVERIFIED (LANG-2 fixtures: a requested view that is not ready)."""
    result = deepcopy(result)
    body = {key: deepcopy(value) for key, value in result.items() if key != '__meta'}
    body['output_language'] = 'en'
    master = make_master(body)
    views = empty_presentations(master, requested)
    from app.features.plan_generation.infrastructure.fixture_provider import fixture_translation
    for language in LANGUAGES[1:]:
        if language == not_ready:
            views['presentations'][language].update(state='UNVERIFIED', reason='semantic_fidelity_not_verified')
            continue
        # Preserve punctuation and signs: joining 160/100 as '160 100'
        # changes its parsed value to a thousands-grouped 160100.
        texts = {path: fixture_translation(text, language)
                 for path, text in _authored_texts(master).items()}
        views['presentations'][language].update(
            state='READY', text_by_path=texts, reason='synthetic_contract_fixture',
            revision=content_revision([master['revision'], language, texts]))
    views['displayed_language'] = 'en' if requested == not_ready else requested
    # A generated plan's release contract includes its doctor-facing review in every language (wave 5, A-04):
    # the fixture states it READY with its fixture translations, as a generation whose VERIFY confirmed it.
    provenance = ((result.get('__meta') or {}).get('artifact') or {}).get('disclosure_provenance') or []
    views['review'] = {'scope': 'doctor_review', 'languages': {
        language: {'state': 'READY', 'unverified_detail': [], 'text_by_requirement': {},
                   'text_by_disclosure': {str(row['disclosure_id']): fixture_translation(str(row.get('text') or ''), language)
                                          for row in provenance if isinstance(row, dict) and row.get('disclosure_id')}}
        for language in LANGUAGES[1:]}}
    meta = result.setdefault('__meta', {})
    # An edited fixture has a current contract outside the immutable artifact.
    artifact = meta.get('artifact')
    already_signed = isinstance(artifact, dict) and 'artifact_signature' in artifact
    target = meta if 'clinical_master' in meta or already_signed else meta.setdefault('artifact', {})
    target.update(clinical_master=master, plan_presentations=views)
    if target is not meta:
        # Publication order matters even for synthetic fixtures. Once signed,
        # the original artifact is never rewritten or silently repaired here.
        from app.features.plan_generation.application.pipeline.plan_body import artifact_signature
        target['artifact_signature'] = artifact_signature(target)
    return result
