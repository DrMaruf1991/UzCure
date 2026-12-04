"""Deterministic failure-first regression tests for the latest production capture (v1260-remediated)
and candidate engine fixes:
  1. Taxonomy false positives (substring/stem rules and specialty fallbacks) vs exact mappings.
  2. Safety-boundary metadata preservation (AUTHOR card + VERIFY registry object) on the 3 live probe rows.
  3. Content-bound vector cache reuse across metadata/receipt-only changes, invalidation on doc/ID/model/dim/version
     changes, corruption rejection, and historical snapshot replay for old jobs (including on real PostgreSQL).
  4. Internal evidence provenance & classification: no synthesized 'Direct evidence supporting ...' /
     'Specialty rehabilitation guideline supporting ...' passages, no indirect_specialty_guideline / low-certainty /
     case_report passed as verified direct evidence, non-harm domain restriction, and PubMed fallback.

No provider calls are made. Designed to run unchanged against BOTH the captured latest production engine
(to prove fail-before) and the fixed candidate engine (to prove pass-after).
"""
from __future__ import annotations

import copy
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from uzcure_v4 import core, engine
from uzcure_v4.api import App
from uzcure_v4.config import Settings
from uzcure_v4.registry import Registry, rows_from_file
from uzcure_v4.service import Service
from uzcure_v4.store import MemoryStore

SAMPLE = Path(__file__).resolve().parent / "fixtures" / "registry_v1259_sample.jsonl"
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
        "applicable_conditions": [],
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


class TaxonomyNoSubstringFalsePositivesTests(unittest.TestCase):
    """Exact mappings must hold; substring/inside-word stems and specialty fallbacks must never invent diagnoses."""

    def test_inside_word_substring_false_positives_do_not_map(self):
        cases = [
            ("EX_ICU_1", "amputee_prosthetic", ["hip_disarticulation_prosthesis"], "icu_acquired_weakness"),
            ("EX_ICU_2", "msk", ["acromioclavicular_joint_reconstruction"], "icu_acquired_weakness"),
            ("EX_DIAB", "metabolic", ["prediabetes"], "diabetes_mellitus"),
            ("EX_ALS_1", "neuro", ["radial_nerve_palsy_wrist_drop"], "amyotrophic_lateral_sclerosis"),
            ("EX_ALS_2", "pediatric", ["cerebral_palsy_gmfcs_1_2"], "amyotrophic_lateral_sclerosis"),
            ("EX_ILD", "cognitive_rehab", ["mild_cognitive_impairment"], "interstitial_lung_disease"),
            ("EX_FRAC_1", "amputee_prosthetic", ["transhumeral_amputation"], "fracture_unspecified"),
            ("EX_FRAC_2", "msk", ["glenohumeral_subluxation"], "fracture_unspecified"),
        ]
        rows = [_row(eid, specialty=spec, applicable_conditions=conds) for eid, spec, conds, _ in cases]
        reg = Registry(rows)
        for eid, _, conds, forbidden in cases:
            with self.subTest(exercise_id=eid, conditions=conds, forbidden=forbidden):
                self.assertNotIn(forbidden, reg.by_id[eid]["_codes"])

    def test_name_and_category_substrings_do_not_invent_diagnoses(self):
        rows = [
            _row("EX_NAME_ALS", specialty="geriatric",
                 canonical_name="Vivifrail Wheel D Brisk Stair-Climbing Aerobic Intervals",
                 applicable_conditions=["unmapped_custom_label"]),
            _row("EX_NAME_ICU", specialty="sports",
                 canonical_name="Half-Kneeling Medicine-Ball Perpendicular Rotational Wall Throw",
                 applicable_conditions=["unmapped_custom_label"]),
            _row("EX_NAME_ACL", specialty="pediatric",
                 canonical_name="Reciprocal Hands-and-Knees Crawling Over Soft Obstacle",
                 applicable_conditions=["unmapped_custom_label"]),
        ]
        reg = Registry(rows)
        self.assertNotIn("amyotrophic_lateral_sclerosis", reg.by_id["EX_NAME_ALS"]["_codes"])
        self.assertNotIn("icu_acquired_weakness", reg.by_id["EX_NAME_ICU"]["_codes"])
        self.assertNotIn("acl_reconstruction", reg.by_id["EX_NAME_ACL"]["_codes"])

    def test_specialty_fallback_does_not_assign_unrelated_diagnosis_code(self):
        rows = [
            _row("EX_SPEC_SPORTS", specialty="sports", applicable_conditions=["completely_unmapped_label_x"]),
            _row("EX_SPEC_CARDIAC", specialty="cardiac", applicable_conditions=["completely_unmapped_label_y"]),
            _row("EX_SPEC_MSK", specialty="msk", applicable_conditions=["completely_unmapped_label_z"]),
        ]
        reg = Registry(rows)
        self.assertEqual(reg.by_id["EX_SPEC_SPORTS"]["_codes"], [])
        self.assertEqual(reg.by_id["EX_SPEC_CARDIAC"]["_codes"], [])
        self.assertEqual(reg.by_id["EX_SPEC_MSK"]["_codes"], [])

    def test_valid_exact_mappings_still_work(self):
        rows = [
            _row("EX_EXACT_1", applicable_conditions=["hypertrophic_burn_scar"]),
            _row("EX_EXACT_2", applicable_conditions=["Hypertrophic Burn Scar"]),
            _row("EX_EXACT_3", applicable_conditions=["stroke"]),
        ]
        reg = Registry(rows)
        self.assertEqual(reg.by_id["EX_EXACT_1"]["_codes"], ["hypertrophic_burn_scar"])
        self.assertEqual(reg.by_id["EX_EXACT_2"]["_codes"], ["hypertrophic_burn_scar"])
        self.assertEqual(reg.by_id["EX_EXACT_3"]["_codes"], ["stroke"])


class SafetyBoundaryPreservationTests(unittest.TestCase):
    """Exact 3 rows from latest-live-safety-boundaries-corrected-before.txt must preserve full safety metadata."""

    @staticmethod
    def _three_rows() -> list[dict]:
        return [
            _row(
                "AMPUPROS_005",
                canonical_name="Residual Limb Positioning (Prone)",
                contraindications=["unhealed_surgical_wound", "severe_cardiopulmonary_intolerance", "unstable_fracture"],
                precautions=[
                    "inspect_residual_limb_and_contralateral_foot_skin_before_and_after_every_session",
                    "prevent_hip_and_knee_flexion_contractures_avoid_pillows_under_residual_limb",
                    "verify_prosthetic_alignment_suspension_and_parallel_bar_support_during_early_gait",
                ],
                allowed_phases=["postoperative", "subacute", "chronic", "community"],
            ),
            _row(
                "HIP_AQUATIC_001",
                canonical_name="Aquatic Hip Abduction",
                contraindications=[
                    "open_wound", "incision_not_healed", "indwelling_catheter", "foley_catheter",
                    "urinary_incontinence", "active_uti", "uncontrolled_incontinence",
                ],
                precautions=[
                    "Wait until incision healed (usually 2-4 weeks)",
                    "With multiple sclerosis, keep water below 29 °C as specified in this programme.",
                ],
                allowed_phases=["strengthening", "advanced"],
            ),
            _row(
                "ACL_BIKE_001",
                canonical_name="Stationary Bike",
                contraindications=["acute_hemarthrosis", "unstable_graft"],
                precautions=[
                    "Need approximately 110 deg flexion for full rotation",
                    "Start with partial rotations if limited ROM",
                ],
                allowed_phases=["early_motion", "strengthening", "advanced"],
            ),
        ]

    def test_author_card_preserves_all_contraindications_precautions_and_phases(self):
        reg = Registry(self._three_rows())
        for raw in self._three_rows():
            card = core.card(reg.by_id[raw["exercise_id"]])
            with self.subTest(exercise_id=raw["exercise_id"]):
                self.assertEqual(card.get("contraindications"), raw["contraindications"])
                self.assertEqual(card.get("precautions"), raw["precautions"])
                phases = card.get("allowed_phases") if "allowed_phases" in card else card.get("phases")
                self.assertEqual(phases, raw["allowed_phases"])

    def test_verify_payload_preserves_all_contraindications_precautions_and_phases(self):
        rows = self._three_rows()
        reg = Registry(rows)
        plan = {
            "phases": [{
                "name": "Phase 1", "goal": "Recovery", "duration_weeks": 4,
                "progression": {"text": "Progress", "source_ids": [], "unsourced": False},
                "exercises": [
                    {"exercise_id": r["exercise_id"], "need_id": "n1", "sets": 2, "reps": 10,
                     "hold_seconds": 0, "duration_minutes": 0, "frequency": "3x/week",
                     "intensity": "RPE 3", "note": "Careful", "adaptation": "", "evidence_ids": []}
                    for r in rows
                ],
            }],
            "statements": [], "doctor_questions": [], "goal_measures": [],
            "needs_disposition": [], "uncovered_needs": [], "medication_schedule": [],
            "diet": {"principles": [], "emphasize": [], "limit": [], "avoid": []},
        }
        items = {item["exercise"]: item["registry"]
                 for item in engine.items_for_verify(plan, {}, reg) if item["type"] == "exercise"}
        for raw in rows:
            reg_obj = items[raw["canonical_name"]]
            with self.subTest(exercise_id=raw["exercise_id"]):
                self.assertEqual(reg_obj.get("contraindications"), raw["contraindications"])
                self.assertEqual(reg_obj.get("precautions"), raw["precautions"])
                self.assertEqual(reg_obj.get("allowed_phases"), raw["allowed_phases"])


class ContentBoundVectorCacheTests(unittest.TestCase):
    """Metadata/receipt-only changes must reuse verified vectors with 0 provider calls while preserving snapshots."""

    def test_metadata_and_receipt_only_changes_reuse_vectors_without_provider_calls(self):
        base_rows = rows_from_file(str(SAMPLE))
        with tempfile.TemporaryDirectory() as directory:
            reg1 = Registry(base_rows, directory)
            vectors = [list(UNIT) for _ in base_rows]
            with patch("uzcure_v4.core.embed", return_value=(vectors, {})) as embed_mock:
                reg1.ensure_vectors()
                self.assertEqual(embed_mock.call_count, 1)
            vec_files_before = sorted(p.name for p in Path(directory).glob("vectors-*.json"))
            self.assertEqual(len(vec_files_before), 1)

            # Metadata-only mutations: version bump, precautions edit, governance_tier, dose_review receipt, extra cols
            meta_rows = copy.deepcopy(base_rows)
            meta_rows[0]["version"] = (meta_rows[0].get("version") or 1) + 1
            meta_rows[0]["precautions"] = list(meta_rows[0].get("precautions") or []) + ["Extra clinical precaution"]
            meta_rows[0]["governance_tier"] = "CLINICIAN_REVIEWED"
            meta_rows[0]["dose_review"] = {"review_id": "rev-1", "status": "accepted"}
            meta_rows[0]["extra_54col_field"] = "ignored_by_doc"

            reg2 = Registry(meta_rows, directory)
            self.assertNotEqual(reg1.content_hash, reg2.content_hash)
            self.assertEqual(reg1.docs, reg2.docs)
            self.assertEqual(reg1.vector_cache_hash, reg2.vector_cache_hash)
            self.assertEqual(reg1._vec_path(), reg2._vec_path())
            self.assertEqual(reg2.vecs, vectors)

            with patch("uzcure_v4.core.embed", side_effect=AssertionError("provider must not be called")):
                reg2.ensure_vectors()
            vec_files_after = sorted(p.name for p in Path(directory).glob("vectors-*.json"))
            self.assertEqual(vec_files_after, vec_files_before)

    def test_changed_document_or_ids_or_model_invalidates_vector_cache(self):
        base_rows = rows_from_file(str(SAMPLE))
        with tempfile.TemporaryDirectory() as directory:
            reg1 = Registry(base_rows, directory)
            vectors = [list(UNIT) for _ in base_rows]
            with patch("uzcure_v4.core.embed", return_value=(vectors, {})):
                reg1.ensure_vectors()

            # 1) Changed _doc input (aliases)
            doc_changed = copy.deepcopy(base_rows)
            doc_changed[0]["aliases"] = list(doc_changed[0].get("aliases") or []) + ["new activity alias"]
            reg_doc = Registry(doc_changed, directory)
            self.assertNotEqual(reg1.vector_cache_hash, reg_doc.vector_cache_hash)
            self.assertIsNone(reg_doc.vecs)

            # 2) Changed exercise_id set
            id_changed = copy.deepcopy(base_rows[:-1])
            reg_id = Registry(id_changed, directory)
            self.assertNotEqual(reg1.vector_cache_hash, reg_id.vector_cache_hash)
            self.assertIsNone(reg_id.vecs)

            # 3) Changed model / dimensions / document_version
            with patch.object(core, "EMBEDDING_MODEL", "other-embedding-model"):
                reg_model = Registry(base_rows, directory)
                self.assertNotEqual(reg1.vector_cache_hash, reg_model.vector_cache_hash)
                self.assertIsNone(reg_model.vecs)

            with patch.object(core, "EMBEDDING_DIMENSIONS", core.EMBEDDING_DIMENSIONS + 1):
                reg_dim = Registry(base_rows, directory)
                self.assertNotEqual(reg1.vector_cache_hash, reg_dim.vector_cache_hash)
                self.assertIsNone(reg_dim.vecs)

            with patch.object(Registry, "DOCUMENT_VERSION", "v3_activity"):
                reg_ver = Registry(base_rows, directory)
                self.assertNotEqual(reg1.vector_cache_hash, reg_ver.vector_cache_hash)
                self.assertIsNone(reg_ver.vecs)

    def test_corrupted_content_bound_cache_is_rejected_and_historical_snapshots_survive(self):
        base_rows = rows_from_file(str(SAMPLE))
        with tempfile.TemporaryDirectory() as directory:
            reg1 = Registry(base_rows, directory)
            vectors = [list(UNIT) for _ in base_rows]
            with patch("uzcure_v4.core.embed", return_value=(vectors, {})):
                reg1.ensure_vectors()
            settings = Settings(data_dir=directory, job_store="memory")
            svc = Service(settings, reg1, MemoryStore())
            try:
                old_hash = reg1.content_hash
                snap_path = Path(directory) / f"registry-{old_hash}.jsonl"
                self.assertTrue(snap_path.exists())

                # Metadata-only reload: snapshot for old_hash stays intact AND vectors are reused
                meta_rows = copy.deepcopy(base_rows)
                meta_rows[0]["precautions"] = list(meta_rows[0].get("precautions") or []) + ["Updated precaution"]
                reg2 = Registry(meta_rows, directory)
                self.assertEqual(reg2.vecs, vectors)
                svc.reg = reg2
                self.assertTrue(snap_path.exists())
                self.assertTrue((Path(directory) / f"registry-{reg2.content_hash}.jsonl").exists())

                # Old job recorded on old_hash resolves its exact historical snapshot
                old_job = {"id": "oldjob1", "registry_hash": old_hash, "contract": "platform", "status": "done"}
                resolved = svc._resolve_job_registry(old_job)
                self.assertEqual(resolved.content_hash, old_hash)
                self.assertEqual(resolved.by_id[base_rows[0]["exercise_id"]]["precautions"],
                                 base_rows[0]["precautions"])

                # Corrupting the vector cache file is rejected cleanly without touching snapshots
                vec_path = reg2._vec_path()
                bad = json.loads(vec_path.read_text(encoding="utf-8"))
                bad["contract"]["documents_hash"] = "0" * 64
                vec_path.write_text(json.dumps(bad), encoding="utf-8")
                self.assertIsNone(Registry(meta_rows, directory).vecs)
                self.assertTrue(snap_path.exists())
            finally:
                svc.pool.shutdown(wait=False)


class InternalEvidenceClassificationTests(unittest.TestCase):
    """Synthesized 'Direct evidence supporting ...' claims and indirect specialty guidelines must NOT be passed
    as verified direct evidence; exact provenance is kept and PubMed fallback runs."""

    def test_indirect_specialty_guideline_and_low_certainty_are_excluded_from_internal_evidence(self):
        rows = [
            _row(
                "EX_INDIRECT",
                specialty="msk",
                applicable_conditions=["knee_osteoarthritis"],
                evidence_pmids=["31278997", "39990001", "39990002"],
                evidence_provenance={
                    "verified_sources": [
                        {
                            "pmid": "31278997",
                            "title": "OARSI guidelines for the non-surgical management of knee, hip, and polyarticular osteoarthritis.",
                            "year": 2019,
                            "society": "OARSI",
                            "evidence_type": "indirect_specialty_guideline",
                            "section_or_recommendation": "Specialty rehabilitation guideline supporting Single Leg Balance.",
                        },
                        {
                            "pmid": "39990001",
                            "title": "Case report of knee osteoarthritis balance training.",
                            "year": 2022,
                            "society": "",
                            "evidence_type": "case_report",
                        },
                        {
                            "pmid": "39990002",
                            "title": "Very low certainty systematic review of knee osteoarthritis balance training.",
                            "year": 2023,
                            "society": "",
                            "evidence_type": "systematic_review_very_low_certainty",
                        },
                    ]
                },
            )
        ]
        reg = Registry(rows)
        hits = reg.internal_evidence_for_domain(
            "progression_limits",
            "OARSI guidelines for knee osteoarthritis non-surgical management balance training",
            frozenset({"knee_osteoarthritis"}),
            reg.rows,
            k=3,
        )
        self.assertEqual(hits, [], f"Indirect/low-certainty sources must not be returned as direct internal evidence: {hits}")
        # Provenance on the exercise card itself is still preserved
        card = core.card(reg.by_id["EX_INDIRECT"])
        self.assertEqual(card["evidence_pmids"], ["31278997", "39990001", "39990002"])

    def test_synthesized_direct_evidence_sentence_is_never_emitted_as_passage(self):
        rows = rows_from_file(str(SAMPLE))
        reg = Registry(rows)
        burn = reg.by_id["BURN_CFU_PROLONGED_STRETCH_001"]
        hits = reg.internal_evidence_for_domain(
            "progression_limits",
            "burn care practice guidelines for prolonged stretching of a hypertrophic burn scar",
            frozenset({"hypertrophic_burn_scar"}),
            [burn],
            k=3,
        )
        self.assertTrue(hits, "Direct exercise guideline source should still be available with exact bibliographic title")
        for hit in hits:
            self.assertNotIn("Direct evidence supporting", hit["passage"])
            self.assertNotIn("Specialty rehabilitation guideline supporting", hit["passage"])
            self.assertIn(hit["title"], hit["passage"])
            self.assertEqual(hit["source_channel"], "internal_registry")
            self.assertNotEqual(hit["retraction_status"], "pubmed_current")
            self.assertNotEqual(hit["retraction_status"], "verified_internal_registry")

    def test_indirect_only_row_falls_back_to_pubmed(self):
        rows = [
            _row(
                "ACL_BALANCE_SINGLE_001",
                specialty="msk",
                applicable_conditions=["knee_osteoarthritis"],
                evidence_pmids=["31278997"],
                evidence_provenance={
                    "verified_sources": [{
                        "pmid": "31278997",
                        "title": "OARSI guidelines for the non-surgical management of knee, hip, and polyarticular osteoarthritis.",
                        "year": 2019,
                        "society": "OARSI",
                        "evidence_type": "indirect_specialty_guideline",
                    }]
                },
            )
        ]
        reg = Registry(rows)
        reg.vecs = [list(UNIT)]
        # Verify internal_evidence_for_domain returns empty so engine falls back to PubMed
        self.assertEqual(
            reg.internal_evidence_for_domain(
                "progression_limits",
                "OARSI guidelines for non-surgical management of knee osteoarthritis",
                frozenset({"knee_osteoarthritis"}),
                reg.rows,
                k=3,
            ),
            [],
        )


@unittest.skipUnless(os.environ.get("V4_TEST_PG_URL"), "requires V4_TEST_PG_URL")
class PostgresContentBoundCacheAndSnapshotTests(unittest.TestCase):
    """Real PostgreSQL: receipt acceptance / metadata edits reuse verified vectors (0 provider calls, 0 extra
    vector files) while keeping historical registry snapshots intact for old jobs; _doc() edits invalidate cache."""

    def test_receipt_acceptance_reuses_vectors_and_preserves_old_job_snapshot_on_postgres(self):
        import concurrent_harness as H

        db = H.Database()
        try:
            row1 = H.fixture_row(1)
            row2 = H.fixture_row(2)
            db.insert(row1)
            db.insert(row2)
            vectors = [list(UNIT), list(UNIT)]
            with tempfile.TemporaryDirectory() as directory:
                settings = Settings(
                    openai_api_key="sk-test-not-real",
                    registry_source="postgres",
                    database_url=db.url,
                    data_dir=directory,
                    job_store="memory",
                    registry_sync_interval_s=0,
                )
                with patch("uzcure_v4.core.embed", return_value=(vectors, {})) as embed_boot:
                    app = App(settings)
                try:
                    self.assertEqual(embed_boot.call_count, 1)
                    old_hash = app.svc.reg.content_hash
                    old_vec_hash = app.svc.reg.vector_cache_hash
                    old_snap = Path(directory) / f"registry-{old_hash}.jsonl"
                    self.assertTrue(old_snap.exists())
                    self.assertEqual(app.svc.reg.receipts["valid"], 0)
                    vec_files_boot = sorted(p.name for p in Path(directory).glob("vectors-*.json"))
                    self.assertEqual(len(vec_files_boot), 1)

                    # Accept a dose-review receipt in PostgreSQL (no _doc() change)
                    db.accept(row1["exercise_id"], audit_id=101)
                    with patch("uzcure_v4.core.embed", side_effect=AssertionError("must not re-embed on receipt change")):
                        res = app.reload_registry(force=False)
                    self.assertTrue(res["reloaded"])
                    self.assertEqual(app.svc.reg.receipts["valid"], 1)
                    self.assertNotEqual(app.svc.reg.content_hash, old_hash)
                    self.assertEqual(app.svc.reg.vector_cache_hash, old_vec_hash)
                    self.assertEqual(app.svc.reg.vecs, vectors)
                    self.assertEqual(sorted(p.name for p in Path(directory).glob("vectors-*.json")), vec_files_boot)

                    # Historical snapshot for old_hash is untouched and replays without the new receipt
                    self.assertTrue(old_snap.exists())
                    old_job = {"id": "pgold1", "registry_hash": old_hash, "contract": "platform", "status": "done"}
                    resolved = app.svc._resolve_job_registry(old_job)
                    self.assertEqual(resolved.content_hash, old_hash)
                    self.assertNotIn("dose_review", resolved.by_id[row1["exercise_id"]])

                    # Changing an actual _doc() input (aliases) invalidates vector cache and triggers embedding
                    db.admin.execute(
                        "UPDATE exercise_library SET aliases = %s::json, version = version + 1, updated_at = now() "
                        "WHERE exercise_id = %s",
                        (json.dumps(["changed activity alias"]), row1["exercise_id"]),
                    )
                    with patch("uzcure_v4.core.embed", return_value=(vectors, {})) as embed_doc_change:
                        res2 = app.reload_registry(force=False)
                    self.assertTrue(res2["reloaded"])
                    self.assertEqual(embed_doc_change.call_count, 1)
                    self.assertNotEqual(app.svc.reg.vector_cache_hash, old_vec_hash)
                    self.assertTrue(old_snap.exists())
                finally:
                    app.svc.pool.shutdown(wait=False)
        finally:
            db.close()


if __name__ == "__main__":
    unittest.main()
