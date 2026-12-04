"""Deterministic regression tests for v1261 engine root gaps (RC-ENG-3, RC-ENG-6, RC-ENG-7, dose.py).

Uses actual captured production row shapes (v1260-remediated-20261129) and negative boundary cases:
  1. WHO ICF 3/4/5-digit code extraction, normalization, model-boundary retention (AUTHOR + VERIFY, no 5-item cap),
     retrieval boost on explicit ICF queries, and rejection of malformed codes without inventing diagnoses.
  2. `dose.py` `hold_sec_min/hold_sec_max` interval parsing, single-bound `quantity_limits`, zero-hold sentinel,
     reversed/conflicting withholding, and unchanged-known-dose checks (`hold_min/max`, `hold_seconds`, `hold`).
  3. `dose.py` `V1259_W14_*` standalone string `duration_min` ('15-25 min') parsing, E2/conflict withholding when
     `reps` states a different time (e.g. '20-30 min' or '30 sec'), bare `duration_min` ('20'/20) still withheld,
     W14 per-day session frequency ('Daily (1-2 sessions/day)'), `nightly`/`Nx/workday`/`first N hours`, and
     inverted `rpe_min > rpe_max` guard.
  4. RC-ENG-6 crash guards (JSON-string `display_name`, non-string item in `applicable_conditions`).
  5. RC-ENG-3 unbumped direct SQL edit detected by `reload_registry(force=False)` on real PostgreSQL.
"""
from __future__ import annotations

import unittest

import concurrent_harness as H
from uzcure_v4 import core, dose, engine
from uzcure_v4.registry import Registry

needs_pg = unittest.skipUnless(H.PG_URL, "V4_TEST_PG_URL not set")
EMBED_DIM = getattr(core, "EMBEDDING_DIMENSIONS", 1536)
UNIT = [1.0] + [0.0] * (EMBED_DIM - 1)


def _row(exercise_id: str, **overrides) -> dict:
    base = {
        "exercise_id": exercise_id,
        "canonical_name": f"Exercise {exercise_id}",
        "display_name": {"en": f"Exercise {exercise_id}", "ru": "Упражнение", "uz": "Mashq", "uz-Latn": "Mashq", "uz-Cyrl": "Машқ"},
        "aliases": [],
        "specialty": "msk",
        "body_system": "musculoskeletal",
        "body_region": "knee",
        "category": "strength",
        "subcategory": "isometric",
        "allowed_phases": ["subacute", "strengthening"],
        "applicable_conditions": ["acl_reconstruction"],
        "contraindications": ["acute_fracture"],
        "precautions": ["monitor_pain"],
        "safety_level": "moderate",
        "default_sets": "2-3",
        "default_reps": "10-12",
        "default_hold": "0",
        "default_frequency": "3x/week",
        "dosage_ranges": {"sets_min": 2, "sets_max": 3, "reps_min": 10, "reps_max": 12, "frequency": "3x/week"},
        "equipment_needed": ["none"],
        "supervision_level": "independent",
        "instructions": {"en": "Do it.", "ru": "Делайте.", "uz": "Bajaring.", "uz-Latn": "Bajaring.", "uz-Cyrl": "Бажаринг."},
        "video_url": None,
        "video_status": None,
        "video_managed_object_id": None,
        "amount_requirement": None,
        "evidence_level": "B",
        "evidence_source": "Guideline",
        "evidence_pmids": [],
        "icf_codes": ["b730"],
        "progression_criteria": "Pain-free",
        "next_exercise_id": None,
        "prerequisite_exercise_id": None,
        "difficulty_rank": 2,
        "version": 1,
        "governance_tier": "AUTO_APPROVED",
        "clinical_profile": {},
        "evidence_provenance": {},
    }
    base.update(overrides)
    return base


class WhoIcfFiveDigitCodeTests(unittest.TestCase):
    """RC-ENG-7: 3/4/5-digit WHO ICF codes retained end-to-end; malformed codes rejected; no invented diagnoses."""

    def test_extract_icf_codes_accepts_3_4_5_digit_and_rejects_malformed(self):
        text = (
            "Pain b28016, back pain B28013, joint s75011, gait d450, mobility b7101, env e115. "
            "Malformed: b12 b123456 x730 c28016 b28016a xb28016 foo_b730 b28016_bar d45."
        )
        self.assertEqual(
            core.extract_icf_codes(text),
            ["b28016", "b28013", "s75011", "d450", "b7101", "e115"],
        )

    def test_normalize_icf_codes_handles_list_and_json_string_and_drops_malformed(self):
        raw = ["b710", "B730", "b280", "d410", "d450", "b28016", "b28016", "b12", "b123456", "x730", "", None, 123]
        self.assertEqual(
            core.normalize_icf_codes(raw),
            ["b710", "b730", "b280", "d410", "d450", "b28016"],
        )
        self.assertEqual(
            core.normalize_icf_codes('["b28013", "b28016", "invalid"]'),
            ["b28013", "b28016"],
        )

    def test_author_card_and_verify_preserve_all_6_codes_including_5_digit(self):
        # Actual captured shape of ACL_HEEL_SLIDE_001 (6 ICF codes, 6th is 5-digit b28016)
        row = _row("ACL_HEEL_SLIDE_001", icf_codes=["b710", "b730", "b280", "d410", "d450", "b28016"])
        reg = Registry([row])
        stored = reg.by_id["ACL_HEEL_SLIDE_001"]
        card = core.card(stored)
        self.assertEqual(card["icf_codes"], ["b710", "b730", "b280", "d410", "d450", "b28016"])
        plan = {
            "phases": [{
                "name": "Phase 1", "goal": "ROM", "duration_weeks": 4,
                "progression": {"text": "Progress", "source_ids": [], "unsourced": False},
                "exercises": [{"exercise_id": "ACL_HEEL_SLIDE_001", "need_id": "n1", "sets": 2, "reps": 10,
                               "hold_seconds": 0, "duration_minutes": 0, "frequency": "3x/week",
                               "intensity": "RPE 3", "note": "", "adaptation": "", "evidence_ids": []}],
            }],
            "statements": [], "doctor_questions": [], "goal_measures": [],
            "needs_disposition": [], "uncovered_needs": [], "medication_schedule": [],
            "diet": {"principles": [], "emphasize": [], "limit": [], "avoid": []},
        }
        items = engine.items_for_verify(plan, {}, reg)
        ex_item = next(i for i in items if i["type"] == "exercise")
        self.assertEqual(ex_item["registry"]["icf_codes"], ["b710", "b730", "b280", "d410", "d450", "b28016"])

    def test_slot_search_matches_5_digit_icf_without_inventing_condition_codes(self):
        r_other = _row("ACL_BALANCE_SINGLE_001", canonical_name="Single Leg Balance",
                       applicable_conditions=[], icf_codes=["b710", "b730", "d450"])
        r_target = _row("ACL_HEEL_SLIDE_001", canonical_name="Heel Slide",
                        applicable_conditions=[], icf_codes=["b710", "b730", "b280", "d410", "d450", "b28016"])
        reg = Registry([r_other, r_target])
        reg.vecs = [list(UNIT) for _ in reg.rows]
        # ICF codes must never invent condition codes
        self.assertEqual(reg.by_id["ACL_HEEL_SLIDE_001"]["_codes"], [])
        rows, _ = engine.slot_search(reg, "joint pain b28016", UNIT, frozenset(), 2)
        self.assertEqual(rows[0]["exercise_id"], "ACL_HEEL_SLIDE_001")
        # Malformed 6-digit code must not trigger the 5-digit boost
        rows_bad, _ = engine.slot_search(reg, "b280169", UNIT, frozenset(), 2)
        self.assertEqual(rows_bad[0]["exercise_id"], "ACL_BALANCE_SINGLE_001")


class DoseV1261RootTests(unittest.TestCase):
    """dose.py root fixes: hold_sec_min/max, W14 duration_min, W14 sessions/day, inverted RPE, unchanged known doses."""

    @staticmethod
    def _norm(ranges: dict, **cols) -> dict:
        row = {"exercise_id": "DOSE_V1261_CASE", "specialty": "test", "dosage_ranges": ranges, **cols}
        return dose.normalize_rows([row])[0]["dose_v1"]

    def test_hold_sec_min_max_preserves_full_interval_and_limits(self):
        # Actual captured shape: 1,183 raw / 910 offerable rows use hold_sec_min/hold_sec_max
        d = self._norm({"sets_min": 2, "sets_max": 3, "reps_min": 8, "reps_max": 12,
                        "hold_sec_min": 5, "hold_sec_max": 15, "frequency": "3x/week"})
        self.assertEqual(d["hold_s"], [5, 15])
        self.assertEqual(d["quantity_limits"], {})
        self.assertEqual(d["quantity_withheld"], [])

        # Single-sided hold_sec_max stays one-sided limit (never fabricated [15, 15])
        d_lim = self._norm({"hold_sec_max": 15, "sets_min": 2, "sets_max": 3, "reps_min": 8, "reps_max": 12})
        self.assertIsNone(d_lim["hold_s"])
        self.assertEqual(d_lim["quantity_limits"]["hold_s"],
                         {"min": None, "max": 15, "source": "dosage_ranges.hold_sec_min/hold_sec_max"})

        # Reversed hold_sec_min > hold_sec_max is withheld verbatim
        d_rev = self._norm({"hold_sec_min": 20, "hold_sec_max": 10})
        self.assertIsNone(d_rev["hold_s"])
        self.assertEqual(d_rev["quantity_withheld"][0]["reason"], "reversed_bounds")

    def test_unchanged_known_hold_and_quantity_contracts(self):
        # hold_min/hold_max preserves interval (never collapsed to [max, max])
        d = self._norm({"sets_min": 2, "sets_max": 3, "reps_min": 10, "reps_max": 12,
                        "hold_min": 10, "hold_max": 30, "frequency": "daily"})
        self.assertEqual((d["sets"], d["reps"], d["hold_s"]), ([2, 3], [10, 12], [10, 30]))
        # hold_max alone stays quantity_limits, not fabricated [60, 60]
        d_max = self._norm({"hold_max": 60, "sets_min": 1, "sets_max": 3, "reps_min": 3, "reps_max": 10})
        self.assertIsNone(d_max["hold_s"])
        self.assertEqual(d_max["quantity_limits"]["hold_s"]["max"], 60)
        # default_hold='60s rest' is never misread as hold_s
        d_rest = self._norm({"sets_min": 2, "sets_max": 3, "reps_min": 8, "reps_max": 10}, default_hold="60s rest")
        self.assertIsNone(d_rest["hold_s"])

    def test_w14_standalone_duration_min_string_interval_and_conflict_safety(self):
        # Actual captured V1259_W14_AMP_001 shape (clean time-based W14 row)
        d_clean = self._norm({
            "duration_min": "15-25 min",
            "frequency": "Daily (1-2 sessions/day)",
            "hold": "All wheelchair sitting",
            "reps": "Continuous seated wear",
            "sets": "1",
            "rpe_max": 13,
        })
        self.assertEqual(d_clean["duration_min"], [15, 25])
        self.assertEqual(d_clean["duration_seconds"], ["900", "1500"])
        self.assertEqual(d_clean["type"], "time")
        self.assertEqual(d_clean["quality"], "ok")
        self.assertEqual(d_clean["schedule"]["sessions_per_day"], [1, 2])
        self.assertEqual(d_clean["schedule"]["days_per_week"], [7, 7])
        self.assertEqual(d_clean["duration_withheld"], [])

        # Actual captured V1259_W14_AMP_015 shape (reps + session duration both present -> reps type preserved)
        d_reps = self._norm({
            "duration_min": "15-25 min",
            "frequency": "Daily (1-2 sessions/day)",
            "reps": "10",
            "sets": "3",
            "rpe_max": 13,
        })
        self.assertEqual(d_reps["reps"], [10, 10])
        self.assertEqual(d_reps["sets"], [3, 3])
        self.assertEqual(d_reps["duration_min"], [15, 25])
        self.assertEqual(d_reps["type"], "reps")

        # Actual captured V1259_W14_AMP_002 shape: competing duration_min ('15-25 min') vs reps ('20-30 min') -> WITHHELD
        d_conflict = self._norm({
            "duration_min": "15-25 min",
            "reps": "20-30 min",
            "sets": "1",
            "frequency": "Daily (1-2 sessions/day)",
        }, default_reps="20-30 min")
        self.assertIsNone(d_conflict["duration_min"])
        self.assertIsNone(d_conflict["reps"])
        self.assertEqual({w["reason"] for w in d_conflict["duration_withheld"]}, {"conflicting_statements"})

        # Unit conflict ('30 sec' under duration_min) and non-whole text ('Per burn team splint schedule') stay withheld
        d_unit = self._norm({"duration_min": "30 sec"})
        self.assertIsNone(d_unit["duration_min"])
        self.assertEqual([w["reason"] for w in d_unit["duration_withheld"]], ["unit_conflicts_with_key"])
        d_text = self._norm({"duration_min": "Per burn team splint schedule"})
        self.assertIsNone(d_text["duration_min"])
        self.assertEqual(len(d_text["duration_withheld"]), 1)
        self.assertIn("Per burn team splint schedule", d_text["duration_withheld"][0]["text"])

        # Bare number under duration_min still stays minimum_or_exact_not_stated
        d_bare = self._norm({"duration_min": "20"})
        self.assertIsNone(d_bare["duration_min"])
        self.assertEqual([w["reason"] for w in d_bare["duration_withheld"]], ["minimum_or_exact_not_stated"])

    def test_frequency_w14_and_fable_d7_cases(self):
        self.assertEqual(dose.parse_frequency("Daily (1-2 sessions/day)")["sessions_per_day"], [1, 2])
        self.assertEqual(dose.parse_frequency("Daily (2-3 brief sessions/day)")["sessions_per_day"], [2, 3])
        p = dose.parse_frequency("Daily (1-3 sessions/day, 5-7 days/week)")
        self.assertEqual((p["sessions_per_day"], p["days_per_week"]), ([1, 3], [5, 7]))
        p_night = dose.parse_frequency("Nightly")
        self.assertEqual((p_night["pattern"], p_night["sessions_per_day"], p_night["days_per_week"]),
                         ("scheduled", [1, 1], [7, 7]))
        p_work = dose.parse_frequency("3x/workday")
        self.assertEqual((p_work["pattern"], p_work["sessions_per_day"], p_work["days_per_week"]),
                         ("protocol", None, None))
        self.assertEqual(p_work["trigger"], "3x/workday")
        p_first = dose.parse_frequency("first 48-72 hours")
        self.assertEqual((p_first["pattern"], p_first["sessions_per_day"], p_first["days_per_week"]),
                         ("protocol", None, None))
        self.assertEqual(dose.parse_frequency("na")["pattern"], "unknown")
        self.assertEqual(dose.parse_frequency("progressive")["pattern"], "unknown")

    def test_ambiguous_frequency_classes_never_flatten_or_invent_bounds(self):
        # 1. Disjoint alternatives stay scoped in `alternatives`, never flattened into AUTHOR bounds
        for raw, exp_count in (
            ("daily (Alfredson) or 3x/week (HSR)", 2),
            ("Daily or 5x/week", 2),
            ("daily or 2x daily", 2),
            ("1-2x daily or as needed", 2),
            ("daily or every other day", 2),
        ):
            with self.subTest(alternatives=raw):
                r = _row("FREQ_ALT", dosage_ranges={"sets_min": 2, "sets_max": 3, "reps_min": 8, "reps_max": 12, "frequency": raw})
                r["dose_v1"] = dose.normalize_rows([r])[0]["dose_v1"]
                sc = r["dose_v1"]["schedule"]
                b = engine.dose_bounds(r)
                self.assertEqual(sc["pattern"], "protocol")
                self.assertIsNone(sc["sessions_per_day"])
                self.assertIsNone(sc["days_per_week"])
                self.assertEqual(len(sc["alternatives"]), exp_count)
                self.assertNotIn("sessions_per_day", b)
                self.assertNotIn("days_per_week", b)
                self.assertEqual(b["schedule"]["raw"], raw)

        # 2. Compound multi-component schedules keep both components scoped
        for raw in ("3x/week resistance + daily walking", "5x/week aerobic + 2-3x/week strength", "daily + PRN"):
            with self.subTest(compound=raw):
                sc = dose.parse_frequency(raw)
                self.assertEqual(sc["pattern"], "protocol")
                self.assertIsNone(sc["sessions_per_day"])
                self.assertIsNone(sc["days_per_week"])
                self.assertEqual(len(sc["components"]), 2)

        # 3. Workday schedules never fabricate 5 or 7 days/week
        for raw in ("3x/workday", "daily workdays", "daily_workday"):
            with self.subTest(workday=raw):
                sc = dose.parse_frequency(raw)
                self.assertEqual(sc["pattern"], "protocol")
                self.assertIsNone(sc["days_per_week"])
                self.assertIsNone(sc["sessions_per_day"])

        # 4. Qualitative / open-ended bounds never become closed intervals
        for raw in ("most days", "3x per week minimum", "5x/week minimum", "at least 3x/week", "up to 3x/day"):
            with self.subTest(open_bound=raw):
                sc = dose.parse_frequency(raw)
                self.assertEqual(sc["pattern"], "protocol")
                self.assertIsNone(sc["days_per_week"])
                self.assertIsNone(sc["sessions_per_day"])

        # 5. Hourly / interval schedules are never overridden by leading `daily` and preserve temporal qualifiers
        for raw in ("daily_hourly", "every 2 hours while awake", "hourly", "q2h"):
            with self.subTest(interval=raw):
                sc = dose.parse_frequency(raw)
                self.assertEqual(sc["pattern"], "continuous")
                self.assertIsNone(sc["sessions_per_day"])
                self.assertEqual(sc["trigger"], raw)

        # 6. PRN / tolerance / conditional qualifiers never emit mandatory uniform schedules
        for raw, exp_pat in (
            ("daily_as_needed", "prn"),
            ("daily as tolerated", "protocol"),
            ("2-3x daily as tolerated", "protocol"),
            ("2-3x daily if indicated", "protocol"),
        ):
            with self.subTest(qualified=raw):
                sc = dose.parse_frequency(raw)
                self.assertEqual(sc["pattern"], exp_pat)
                self.assertIsNone(sc["sessions_per_day"])
                self.assertIsNone(sc["days_per_week"])

    def test_intensity_scale_overlap_ceiling_and_single_minute_duration_ambiguity(self):
        # Overlapping Borg 6-20 vs CR10 (0-10) range without explicit scale -> withheld
        self.assertIsNone(self._norm({"rpe_min": 6, "rpe_max": 9})["intensity"])
        # Explicit scale resolves the overlap cleanly
        self.assertEqual(
            self._norm({"rpe_min": 6, "rpe_max": 9, "rpe_scale": "Borg6-20"})["intensity"],
            {"scale": "Borg6-20", "max": 9},
        )
        # Impossible score > 20 on Borg 6-20 -> withheld
        self.assertIsNone(self._norm({"rpe_max": 25})["intensity"])
        # Single-value '20 min' under duration_min remains ambiguous between minimum and exact -> withheld
        d_single = self._norm({"duration_min": "20 min"})
        self.assertIsNone(d_single["duration_min"])
        self.assertEqual([w["reason"] for w in d_single["duration_withheld"]], ["minimum_or_exact_not_stated"])

    def test_inverted_rpe_min_gt_rpe_max_is_not_emitted_as_intensity(self):
        # Actual captured V1259_GERI_004 shape: rpe_min=14, rpe_max=13
        d_inv = self._norm({"sets_min": 3, "sets_max": 3, "reps_min": 8, "reps_max": 10, "rpe_min": 14, "rpe_max": 13})
        self.assertIsNone(d_inv["intensity"])
        # Valid rpe_min <= rpe_max continues to emit intensity unchanged
        d_ok = self._norm({"sets_min": 2, "sets_max": 3, "reps_min": 8, "reps_max": 10, "rpe_min": 11, "rpe_max": 13})
        self.assertEqual(d_ok["intensity"], {"scale": "Borg6-20", "max": 13})


class RegistryCrashGuardsTests(unittest.TestCase):
    """RC-ENG-6: malformed display_name JSON string or non-string applicable_conditions never crash Registry."""

    def test_json_string_display_name_and_dict_condition_do_not_crash(self):
        row = _row(
            "EX_CRASH_GUARD",
            display_name='{"en": "Guard Row", "ru": "Тест", "uz-Latn": "Test", "uz-Cyrl": "Тест"}',
            applicable_conditions=[{"bad": "dict"}, "stroke"],
        )
        reg = Registry([row])
        self.assertEqual(reg.by_id["EX_CRASH_GUARD"]["_codes"], ["stroke"])
        self.assertTrue(reg.docs[0])


@needs_pg
class UnbumpedEditWatcherDetectionTests(unittest.TestCase):
    """RC-ENG-3: an unbumped direct SQL edit (version & updated_at unchanged) must still reload on force=False."""

    def test_unbumped_sql_edit_reloads_on_watcher_sync_and_invalidates_receipt(self):
        db = H.Database()
        self.addCleanup(db.close)
        tmp = H.temp_dir()
        self.addCleanup(tmp.cleanup)
        db.seed(2)
        db.accept("EX_001")
        app = H.boot(db, tmp.name)
        self.assertTrue(engine.has_current_dose_review(app.svc.reg.by_id["EX_001"]))
        # Direct SQL update that bypasses version and updated_at
        db.raw_update("UPDATE exercise_library SET default_reps = '99' WHERE exercise_id = 'EX_001'")
        result = H.sync(app)  # force=False (watcher path)
        self.assertTrue(result["reloaded"], "watcher (force=False) missed an unbumped SQL edit")
        row = app.svc.reg.by_id["EX_001"]
        self.assertEqual(row["default_reps"], "99")
        self.assertFalse(engine.has_current_dose_review(row))
        self.assertFalse(H.sync(app)["reloaded"])


if __name__ == "__main__":
    unittest.main()
