"""Execute the existing generation flow and inspect the actual provider requests."""
from test_concurrent_metadata_and_evidence import registry, run


def test_complete_instructions_and_equipment_reach_author_and_verifier():
    reg = registry()
    originals = {}
    for row in reg.rows:
        original = row['instructions']['en']
        # Safety information at the end is no less authoritative than the prefix.
        row['instructions']['en'] = original + ' Use the recorded starting position.' * 25 + ' Do not use an unstable wheeled chair.'
        row['equipment_needed'] = ['stable chair', 'support rail', 'mat', 'timer', 'prescribed orthosis']
        originals[row['exercise_id']] = row['instructions']['en']
    _, provider, _ = run(reg)
    assert provider.author and provider.verify
    for card in provider.author[0]['candidates']:
        assert card['instructions_en'] == originals[card['exercise_id']]
        assert card['equipment'] == reg.by_id[card['exercise_id']]['equipment_needed']
    by_name = {row['canonical_name']: row for row in reg.rows}
    items = [item for item in provider.verify[0]['items'] if item['type'] == 'exercise']
    assert items
    for item in items:
        row = by_name[item['exercise']]
        assert item['registry_instruction_en'] == originals[row['exercise_id']]
        assert item['registry']['equipment'] == row['equipment_needed']
        assert item['registry']['supervision'] == row.get('supervision_level')


def test_english_clinical_profile_reaches_both_calls_without_foreign_escalation():
    reg = registry()
    for row in reg.rows:
        row['clinical_profile']['safety']['new_guard'] = {'requires_clearance': True}
    _, provider, _ = run(reg)
    by_name = {row['canonical_name']: row for row in reg.rows}
    contexts = [(card, reg.by_id[card['exercise_id']]) for card in provider.author[0]['candidates']]
    contexts += [(item['registry'], by_name[item['exercise']])
                 for item in provider.verify[0]['items'] if item['type'] == 'exercise']
    assert provider.author and provider.verify and contexts
    for offered, row in contexts:
        recorded = offered['recorded_clinical_profile']
        assert recorded['authority'] == 'recorded_unreviewed_context_not_dose_bounds'
        profile = recorded['profile']
        raw = row['clinical_profile']
        assert profile['safety']['localized'] == {'en': raw['safety']['localized']['en']}
        assert profile['safety']['new_guard'] == {'requires_clearance': True}
        assert profile['applicability'] == raw['applicability']
        assert profile['structured_instructions']['en'] == raw['structured_instructions']['en']
        assert set(profile['structured_instructions']) == {'en'}
        assert profile['progression_regression']['localized_progression'] == {
            'en': raw['progression_regression']['localized_progression']['en']}
        assert profile['fitt_vp']['context_profiles'] == raw['fitt_vp']['context_profiles']
        # Provider request construction may not mutate the authoritative source.
        assert 'ru' in raw['safety']['localized']
