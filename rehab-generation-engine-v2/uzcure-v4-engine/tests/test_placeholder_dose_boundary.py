import hashlib
import json
import unittest
from decimal import Decimal

from uzcure_v4 import core, engine
from uzcure_v4.dose import normalize_rows
from uzcure_v4.registry import Registry


def _make_receipt(row, **overrides):
    contract = "registry-dose-review-export/1"
    dose = {
        field: row.get(field)
        for field in (
            "default_sets",
            "default_reps",
            "default_hold",
            "default_frequency",
            "dosage_ranges",
            "amount_requirement",
        )
    }
    digest = hashlib.sha256(
        json.dumps(
            {"contract": contract, "exercise_id": row["exercise_id"], "dose": dose},
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=False,
            allow_nan=False,
        ).encode("utf-8")
    ).hexdigest()
    receipt = {
        "contract": contract,
        "audit_id": 42,
        "review_id": "accept-boundary-1",
        "row_id": 1001,
        "registry_version": 8,
        "source_contract": "registry-metadata-source/3",
        "dose_sha256": digest,
    }
    receipt.update(overrides)
    return receipt


class PlaceholderDoseBoundaryTests(unittest.TestCase):
    def source(self, ranges=None):
        # Actual recorded production placeholder, rare enough to evade frequency-based template detection.
        return {'exercise_id': 'AMPUPROS_005', 'specialty': 'amputee_prosthetic',
                'dosage_ranges': ranges if ranges is not None else {
                    'hold_max': 60, 'reps_max': 10, 'reps_min': 3, 'rpe_max': 10, 'sets_max': 3, 'sets_min': 1}}

    def test_rare_known_placeholder_cannot_become_author_dose(self):
        row = normalize_rows([self.source()])[0]
        self.assertNotEqual(row['dose_v1']['quality'], 'template_suspect')
        self.assertEqual(engine.dose_bounds(row), {})
        self.assertFalse(engine.has_registry_dose(row))

    def test_editing_placeholder_content_does_not_establish_review(self):
        row = normalize_rows([self.source({'duration_min': 2, 'duration_max': 4, 'frequency': 'daily'})])[0]
        self.assertFalse(engine.has_registry_dose(row))
        self.assertEqual(engine.dose_bounds(row), {})

    def test_unknown_range_on_known_placeholder_id_is_not_assumed_verified(self):
        self.assertFalse(engine.has_registry_dose(self.source({})))

    def test_template_amount_cannot_enter_through_typical_exercise_gate(self):
        rows = normalize_rows([{'exercise_id': f'TEMPLATE_{i}', 'specialty': f'specialty_{i % 5}',
                               'dosage_ranges': {'sets_min': 1, 'sets_max': 3, 'reps_min': 5, 'reps_max': 10}}
                              for i in range(30)])
        for row in rows:
            self.assertEqual(row['dose_v1']['quality'], 'template_suspect')
            self.assertEqual(engine.dose_bounds(row), {})
            self.assertFalse(engine.has_registry_dose(row))

    def test_defaults_do_not_certify_a_template_as_reviewed(self):
        row = {'exercise_id': 'TEMPLATE_DEFAULT', 'default_sets': '3', 'default_reps': '10',
               'dose_v1': {'quality': 'template_suspect'}}
        self.assertFalse(engine.has_registry_dose(row))

    def test_bulk_template_copied_to_another_identity_is_still_unreviewed(self):
        row = self.source()
        row['exercise_id'] = 'UNLISTED_COPY'
        row = normalize_rows([row])[0]
        self.assertEqual(engine.dose_bounds(row), {})
        self.assertFalse(engine.has_registry_dose(row))

    def test_current_exported_receipt_releases_pending_id_and_bulk_shape(self):
        raw = self.source()
        raw['dose_review'] = _make_receipt(raw)
        row = normalize_rows([raw])[0]
        self.assertTrue(engine.has_current_dose_review(row))
        self.assertFalse(engine.is_placeholder_dose(row))
        self.assertTrue(engine.has_registry_dose(row))
        offered = engine.dose_bounds(row)
        source = offered.pop('registry_dose_source')
        self.assertEqual(source['status'], 'receipt_bound')
        self.assertEqual(source['fields']['dosage_ranges'], raw['dosage_ranges'])
        limits = offered.pop('quantity_limits')
        self.assertIsNone(limits['hold_s']['min'])
        self.assertEqual(limits['hold_s']['max'], 60)
        self.assertEqual(offered, {'sets': [1, 3], 'reps': [3, 10]})
        # Exported receipt never leaks into AUTHOR card prompt payload.
        card = core.card({**row, 'canonical_name': 'Fixture'})
        self.assertNotIn('dose_review', card)

    def test_current_exported_receipt_overrides_template_suspect_heuristic(self):
        raw_rows = [
            {'exercise_id': f'TEMPLATE_{i}', 'specialty': f'specialty_{i % 5}',
             'dosage_ranges': {'sets_min': 1, 'sets_max': 3, 'reps_min': 5, 'reps_max': 10}}
            for i in range(30)
        ]
        raw_rows[0]['dose_review'] = _make_receipt(raw_rows[0])
        rows = normalize_rows(raw_rows)
        self.assertEqual(rows[0]['dose_v1']['quality'], 'template_suspect')
        self.assertTrue(engine.has_current_dose_review(rows[0]))
        self.assertTrue(engine.has_registry_dose(rows[0]))
        offered = engine.dose_bounds(rows[0])
        source = offered.pop('registry_dose_source')
        self.assertEqual(source['status'], 'receipt_bound')
        self.assertEqual(source['fields']['dosage_ranges'], raw_rows[0]['dosage_ranges'])
        self.assertEqual(offered, {'sets': [1, 3], 'reps': [5, 10]})
        # Unreceipted peers remain withheld.
        self.assertFalse(engine.has_current_dose_review(rows[1]))
        self.assertFalse(engine.has_registry_dose(rows[1]))
        self.assertEqual(engine.dose_bounds(rows[1]), {})

    def test_modified_dose_or_copied_receipt_fails_closed(self):
        raw = self.source()
        receipt = _make_receipt(raw)
        for field, mutated in (
            ('exercise_id', 'OTHER_PENDING_COPY'),
            ('dosage_ranges', {'sets_min': 1, 'sets_max': 4, 'reps_min': 3, 'reps_max': 10}),
            ('default_sets', '3'),
            ('default_reps', '10'),
            ('default_hold', '5'),
            ('default_frequency', 'daily'),
            ('amount_requirement', 'required'),
        ):
            with self.subTest(field=field):
                candidate = {**raw, field: mutated, 'dose_review': dict(receipt)}
                row = normalize_rows([candidate])[0]
                self.assertFalse(engine.has_current_dose_review(row))
                if field == 'exercise_id':
                    # Copied onto another ID carrying the bulk shape: still withheld.
                    self.assertTrue(engine.is_placeholder_dose(row))
                    self.assertFalse(engine.has_registry_dose(row))
                else:
                    # Still listed in PLACEHOLDER_DOSE: stays withheld.
                    self.assertTrue(engine.is_placeholder_dose(row))
                    self.assertFalse(engine.has_registry_dose(row))

    def test_receipt_rejects_bool_zero_negative_ids_bad_contract_and_malformed_values(self):
        raw = self.source()
        for bad in (
            {'audit_id': True},
            {'audit_id': False},
            {'audit_id': 0},
            {'audit_id': -1},
            {'row_id': True},
            {'row_id': 0},
            {'row_id': -5},
            {'registry_version': True},
            {'registry_version': 0},
            {'registry_version': None},
            {'review_id': ''},
            {'review_id': '   '},
            {'source_contract': 'registry-metadata-source/1'},
            {'contract': 'registry-dose-review-export/2'},
            {'extra': 'field'},
        ):
            with self.subTest(bad=bad):
                candidate = {**raw, 'dose_review': _make_receipt(raw, **bad)}
                row = normalize_rows([candidate])[0]
                self.assertFalse(engine.has_current_dose_review(row))
                self.assertTrue(engine.is_placeholder_dose(row))
                self.assertFalse(engine.has_registry_dose(row))

        # Decimal / NaN / non-dict fail closed without raising.
        for bad_ranges in ({'sets_min': Decimal('1')}, {'sets_min': float('nan')}):
            candidate = {**raw, 'dosage_ranges': bad_ranges, 'dose_review': _make_receipt(raw)}
            self.assertFalse(engine.has_current_dose_review(candidate))
            self.assertTrue(engine.is_placeholder_dose(candidate))
        self.assertFalse(engine.has_current_dose_review('not-a-dict'))

    def test_check_and_verify_read_receipt_only_from_registry_never_llm_dict(self):
        raw = {**self.source(), 'canonical_name': 'Fixture', 'instructions': {'en': 'Perform slowly.'}}
        reg = Registry([raw])
        # Even if an LLM-authored plan exercise dict attempts to smuggle a forged dose_review key,
        # engine.check / items_for_verify look up only reg.by_id[exercise_id].
        llm_exercise = {
            'exercise_id': raw['exercise_id'],
            'need_id': 'N1',
            'sets': 2,
            'reps': 8,
            'hold_seconds': None,
            'duration_minutes': None,
            'duration_seconds': None,
            'sessions_per_day': 1,
            'days_per_week': 7,
            'cadence_form': 'weekly',
            'interval_minutes': None,
            'intensity': None,
            'side': None,
            'note': 'Fixture note',
            'adaptation': None,
            'prerequisite': None,
            'dose_review': _make_receipt(raw),
        }
        plan = {
            'phases': [{'name': 'P1', 'goal': 'G1', 'exercises': [llm_exercise],
                        'progression': {'text': 'Progress', 'source_ids': [], 'unsourced': True}}],
            'goal_measures': [], 'statements': [], 'needs_disposition': [], 'diet': None,
        }
        items = engine.items_for_verify(plan, {'assess': {'facts': [], 'restrictions': [], 'medications': [], 'care_needs': [], 'retrieval_needs': []}}, reg)
        ex_item = next(x for x in items if x['type'] == 'exercise')
        self.assertEqual(ex_item['registry']['dose_range'], {})
        self.assertNotIn('dose_review', ex_item['registry'])
