"""AUTHOR is offered the registry's reviewed frequency; code still never fills a missing one.

Final sealed PMC measurement 2026-11-22: 25 of 30 exercises reached the doctor without a frequency although 23 of
their registry rows state one (dose_v1.schedule). dose_bounds() carried volume only, so the prompt's 'inside the
registry dose_range' had no frequency to stay inside. Owner decision 1e169b8 (no registry default filled by code)
is kept: test_individual_structure.test_missing_frequency_is_held_not_filled_from_registry still guards it.
"""
import unittest

from uzcure_v4 import engine as E


def row(quality="ok", pattern="scheduled", spd=(2, 2), dpw=(7, 7)):
    return {"dose_v1": {"type": "reps", "sets": [3, 3], "reps": [10, 10], "duration_min": None, "hold_s": None,
                        "schedule": {"pattern": pattern, "sessions_per_day": list(spd) if spd else None,
                                     "days_per_week": list(dpw) if dpw else None, "raw": "2x daily"},
                        "quality": quality}}


class RegistryFrequencyOffered(unittest.TestCase):
    def test_schedule_is_in_the_offered_range(self):
        self.assertEqual(E.dose_bounds(row()), {"sets": [3, 3], "reps": [10, 10],
                                                "schedule": row()["dose_v1"]["schedule"],
                                                "sessions_per_day": [2, 2], "days_per_week": [7, 7]})

    def test_template_suspect_row_offers_nothing(self):  # the unreviewed bulk placeholder is no dose source
        self.assertEqual(E.dose_bounds(row(quality="template_suspect")), {})

    def test_template_volume_does_not_erase_separately_recorded_frequency(self):
        source = row(quality="template_suspect")
        source['default_frequency'] = 'daily'
        offered = E.dose_bounds(source)
        self.assertEqual(offered.get('schedule', {}).get('raw'), 'daily')
        self.assertEqual(offered.get('days_per_week'), [7, 7])
        self.assertEqual(offered.get('sessions_per_day'), [1, 1])
        self.assertNotIn('sets', offered)
        self.assertNotIn('reps', offered)

    def test_template_volume_with_event_schedule_does_not_invent_counts(self):
        source = row(quality="template_suspect")
        source['default_frequency'] = 'before meals'
        offered = E.dose_bounds(source)
        self.assertEqual(offered.get('schedule', {}).get('raw'), 'before meals')
        self.assertNotIn('days_per_week', offered)
        self.assertNotIn('sessions_per_day', offered)

    def test_unreviewed_duration_default_is_text_not_numeric_authority(self):
        source = row(quality="template_suspect")
        source.update(default_sets='1', default_reps='10-20 minutes', default_hold='0', default_frequency='daily')
        offered = E.dose_bounds(source)
        self.assertNotIn('duration_min', offered)
        self.assertNotIn('sets', offered)
        self.assertEqual(offered['source_defaults']['default_reps'], '10-20 minutes')
        self.assertNotIn('reps', offered)
        self.assertNotIn('hold_s', offered)

    def test_unreviewed_hold_default_remains_verbatim(self):
        source = row(quality="template_suspect")
        source.update(default_hold='10-15 minutes')
        offered = E.dose_bounds(source)
        self.assertNotIn('hold_s', offered)
        self.assertEqual(offered['source_defaults']['default_hold'], '10-15 minutes')

    def test_unparsed_default_is_not_replaced_with_template_numbers(self):
        source = row(quality="template_suspect")
        source.update(default_sets='multiple 3-min', default_reps='10 if tolerated, otherwise 5')
        offered = E.dose_bounds(source)
        self.assertEqual(offered.get('source_defaults'), {'default_sets': 'multiple 3-min', 'default_reps': '10 if tolerated, otherwise 5'})
        self.assertNotIn('sets', offered)
        self.assertNotIn('reps', offered)

    def test_unscheduled_pattern_offers_no_frequency(self):  # "as needed", "every session": no weekly count
        b = E.dose_bounds(row(pattern="trigger"))
        self.assertNotIn("sessions_per_day", b)
        self.assertNotIn("days_per_week", b)

    def test_qualitative_patterns_preserve_source_without_inventing_weekly_counts(self):
        for pattern in ("continuous", "protocol", "event", "prn", "unknown"):
            source = row(pattern=pattern, spd=None, dpw=None)
            source["dose_v1"]["schedule"]["raw"] = "when symptoms occur"
            offered = E.dose_bounds(source)
            self.assertEqual(offered["schedule"], source["dose_v1"]["schedule"])
            self.assertNotIn("sessions_per_day", offered)
            self.assertNotIn("days_per_week", offered)

    def test_partial_schedule_offers_only_what_it_states(self):
        b = E.dose_bounds(row(spd=None, dpw=(3, 3)))
        self.assertEqual(b.get("days_per_week"), [3, 3])
        self.assertNotIn("sessions_per_day", b)


if __name__ == "__main__":
    unittest.main()
