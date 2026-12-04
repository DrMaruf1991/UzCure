"""Focused synthetic regressions; no patient records or clinical approvals."""
from uzcure_v4.engine import detect_risks
from uzcure_v4.cache_contract import code_contract_hash


def test_dexterity_measurement_does_not_create_swallowing_risk():
    for text in ('Nine-Hole Peg time 46 seconds right', '9-hole peg test 46 seconds'):
        assert 'dysphagia_aspiration' not in detect_risks(text)


def test_dexterity_mask_preserves_medical_peg_and_mixed_facts():
    for text in ('PEG time since insertion: 3 weeks', 'PEG test feed tolerated',
                 'Nine-Hole Peg test; PEG tube feeding',
                 '9-hole peg test; documented dysphagia'):
        assert 'dysphagia_aspiration' in detect_risks(text)


def test_data_only_clinical_rule_change_invalidates_contract(tmp_path):
    (tmp_path / 'engine.py').write_text('def run(): pass\n', encoding='utf-8')
    data = tmp_path / 'data'
    data.mkdir()
    rules = data / 'clinical_rules.json'
    rules.write_text('{"risk":"before"}', encoding='utf-8')
    before = code_contract_hash(tmp_path)
    rules.write_text('{"risk":"after"}', encoding='utf-8')
    assert before != code_contract_hash(tmp_path)
