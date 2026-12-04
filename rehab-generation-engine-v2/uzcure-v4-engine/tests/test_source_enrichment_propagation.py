"""The backend's `recorded_source_unreviewed` state must survive export -> hashed JSONL -> AUTHOR card / VERIFY item.

Root (2026-11-29): the backend marks a safety list that still equals its pinned, unreviewed primary-source packet
`recorded_source_unreviewed` (registry_recording.safety_metadata). The canonical export carried only the raw lists
and `core.registry_safety_metadata` recomputed the state from them, so that state arrived here as `recorded`.

The export now writes a `source_enrichment` annotation computed by the backend (its own predicate, no second copy of
the packet here). This file checks what the engine does with it: a valid annotation is applied, a malformed or stale
one never yields `recorded`, a row without one is unchanged, and the annotation is part of the registry hash, the
persisted snapshot and the vector-cache identity. Nothing here approves or reviews a clinical value.
"""
import copy
import hashlib
import json
import os
import tempfile
import unittest
import uuid
from pathlib import Path

from uzcure_v4 import core, engine
from uzcure_v4.registry import Registry, rows_from_file, rows_from_postgres
from uzcure_v4.service import _SnapshotView, _load_verified_snapshot_rows

# 2026-11-29 (concurrent v1259 merge): the direct loader now takes receipts from the backend projection table and
# refuses a database without it. These cases are a database from BEFORE that table, which is served only in the
# explicit legacy mode; the guards under test are unchanged and run in that mode.
LEGACY = "legacy_verified_absent"

KEY = "source_enrichment"
EXPORT_CONTRACT = "registry-source-enrichment-export/1"
SOURCE_CONTRACT = "registry-source-enrichment/1"
UNREVIEWED = "recorded_source_unreviewed"
PACKET_SHA256 = "5325452dff49cb9e8edec3efd1e42c16b89c750778e6f0b737fe94aa61b61e64"
SAFETY = ("contraindications", "precautions")
# The same vector is asserted against the backend builder in
# backend tests/unit/test_registry_source_enrichment_export.py (test_engine_parity_golden_vector).
GOLDEN_ROW = {"exercise_id": "GOLDEN_ENRICHMENT_001", "applicable_conditions": ["synthetic_condition"],
              "contraindications": None, "precautions": ["Synthetic précaution — 1", "Synthetic precaution 2"]}
GOLDEN_FIELDS = ["applicable_conditions", "precautions"]
GOLDEN_SHA256 = "9d270f98478043ee07bb42ad0c0ce078fb6c2ebfb100390509ab77dcacd75677"


def digest(row, fields, packet_sha256=PACKET_SHA256):
    """The export contract, written out independently of the code under test."""
    payload = {"contract": EXPORT_CONTRACT, "source_contract": SOURCE_CONTRACT, "packet_sha256": packet_sha256,
               "state": UNREVIEWED, "exercise_id": row["exercise_id"],
               "values": {field: row.get(field) for field in fields}}
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False)
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def annotate(row, fields):
    fields = sorted(fields)
    return {**row, KEY: {"contract": EXPORT_CONTRACT, "source_contract": SOURCE_CONTRACT,
                         "packet_sha256": PACKET_SHA256, "state": UNREVIEWED, "fields": fields,
                         "fields_sha256": digest(row, fields)}}


def base(**overrides):
    row = {"exercise_id": "ENRICH_BOUNDARY", "canonical_name": "Enrichment boundary fixture", "specialty": "msk",
           "applicable_conditions": ["knee_osteoarthritis"], "contraindications": None,
           "precautions": ["Source statement one", "Source statement two"],
           "allowed_phases": ["recorded_phase"], "instructions": {"en": "Recorded instruction."}}
    row.update(overrides)
    return row


def verify_registry(source, registry=None):
    registry = registry or Registry([source])
    plan = {"phases": [{"goal": "Recorded goal", "exercises": [
        {"exercise_id": source["exercise_id"], "need_id": "N1", "note": ""}]}], "statements": []}
    return engine.items_for_verify(plan, {}, registry, {"ex0_0"})[0]["registry"]


def author_card(source):
    return core.card(Registry([source]).by_id[source["exercise_id"]])


BOUNDARIES = (("AUTHOR card", author_card), ("VERIFY item", verify_registry))


class ValidAnnotation(unittest.TestCase):
    def test_unreviewed_safety_state_reaches_author_and_verify(self):
        source = annotate(base(), ["precautions"])
        for name, build in BOUNDARIES:
            with self.subTest(boundary=name):
                offered = build(source)
                self.assertEqual(offered["safety_metadata_recording"],
                                 {"contraindications": "not_recorded", "precautions": UNREVIEWED})
                self.assertEqual(offered["precautions"], source["precautions"])  # every value still shown
                self.assertIsNone(offered["contraindications"])
                self.assertNotIn("conditions_recording", offered)

    def test_each_field_is_marked_only_when_named(self):
        both = base(contraindications=["Source restriction"])
        for fields in (["contraindications"], ["precautions"], ["contraindications", "precautions"]):
            source = annotate(both, fields)
            for name, build in BOUNDARIES:
                with self.subTest(boundary=name, fields=fields):
                    states = build(source)["safety_metadata_recording"]
                    for field in SAFETY:
                        self.assertEqual(states[field], UNREVIEWED if field in fields else "recorded")

    def test_unreviewed_condition_list_is_stated_at_both_boundaries(self):
        source = annotate(base(), ["applicable_conditions", "precautions"])
        for name, build in BOUNDARIES:
            with self.subTest(boundary=name):
                offered = build(source)
                self.assertEqual(offered["conditions_recording"], UNREVIEWED)
                self.assertEqual(offered["safety_metadata_recording"]["precautions"], UNREVIEWED)

    def test_golden_vector_matches_the_backend_builder(self):
        self.assertEqual(digest(GOLDEN_ROW, GOLDEN_FIELDS), GOLDEN_SHA256)
        golden = annotate(GOLDEN_ROW, GOLDEN_FIELDS)
        self.assertEqual(core.source_enrichment_fields(golden), tuple(GOLDEN_FIELDS))

    def test_offered_objects_are_copies(self):
        registry = Registry([annotate(base(), ["precautions"])])
        row = registry.by_id["ENRICH_BOUNDARY"]
        card = core.card(row)
        card["safety_metadata_recording"]["precautions"] = "recorded"
        card["precautions"].append("model text")
        self.assertEqual(core.card(row)["safety_metadata_recording"]["precautions"], UNREVIEWED)
        self.assertEqual(core.card(row)["precautions"], ["Source statement one", "Source statement two"])


class RowsWithoutAnnotationAreUnchanged(unittest.TestCase):
    def test_exact_previous_output(self):
        cases = [(None, "not_recorded"), ([], "recorded_none"), (["A restriction"], "recorded"),
                 ([None, "", "None (adapt to ability)"], "not_recorded")]
        for stored, state in cases:
            with self.subTest(stored=stored):
                source = base(contraindications=stored)
                self.assertEqual(core.registry_safety_metadata(source), {
                    "contraindications": stored, "precautions": source["precautions"],
                    "safety_metadata_recording": {"contraindications": state, "precautions": "recorded"},
                    "allowed_phases": ["recorded_phase"]})
                self.assertEqual(core.source_enrichment_fields(source), ())

    def test_shared_state_vocabulary(self):
        # The four states of the platform contract (registry_recording); no engine-only state exists.
        seen = set()
        for source in (base(contraindications=None), base(contraindications=[]), base(contraindications=["x"]),
                       annotate(base(), ["precautions"]), {**base(), KEY: None}):
            seen |= set(core.registry_safety_metadata(source)["safety_metadata_recording"].values())
        self.assertEqual(seen, {"not_recorded", "recorded_none", "recorded", UNREVIEWED})


def corruptions():
    good = annotate(base(contraindications=["Source restriction"]), ["contraindications", "precautions"])
    envelope = good[KEY]

    def with_envelope(**changes):
        return {**good, KEY: {**envelope, **changes}}

    def without(key):
        return {**good, KEY: {k: v for k, v in envelope.items() if k != key}}

    cases = {
        "null annotation": {**good, KEY: None},
        "text annotation": {**good, KEY: "recorded"},
        "list annotation": {**good, KEY: ["precautions"]},
        "empty object": {**good, KEY: {}},
        "boolean annotation": {**good, KEY: False},
        "extra key": with_envelope(clinical_approval=True),
        "other export contract": with_envelope(contract="registry-source-enrichment-export/2"),
        "other source contract": with_envelope(source_contract="registry-source-enrichment/2"),
        "state recorded": with_envelope(state="recorded"),
        "state reviewed": with_envelope(state="reviewed"),
        "state null": with_envelope(state=None),
        "packet pin not hex": with_envelope(packet_sha256="z" * 64),
        "packet pin short": with_envelope(packet_sha256=PACKET_SHA256[:63]),
        "packet pin upper": with_envelope(packet_sha256=PACKET_SHA256.upper()),
        "packet pin number": with_envelope(packet_sha256=5),
        "packet pin changed after digest": with_envelope(packet_sha256="a" * 64),
        "fields empty": with_envelope(fields=[]),
        "fields text": with_envelope(fields="precautions"),
        "fields object": with_envelope(fields={"precautions": True}),
        "fields unsorted": with_envelope(fields=["precautions", "contraindications"]),
        "fields duplicated": with_envelope(fields=["precautions", "precautions"]),
        "fields unknown name": with_envelope(fields=["contraindications", "dosage_ranges"]),
        "fields non text": with_envelope(fields=[1, 2]),
        "fields narrowed after digest": with_envelope(fields=["precautions"]),
        "digest wrong": with_envelope(fields_sha256="0" * 64),
        "digest number": with_envelope(fields_sha256=7),
        "digest null": with_envelope(fields_sha256=None),
        "value edited after export": {**good, "precautions": ["Source statement one"]},
        "value appended after export": {**good, "precautions": [*good["precautions"], "Added later"]},
        "moved to another exercise": {**good, "exercise_id": "OTHER_EXERCISE"},
    }
    for key in envelope:
        cases[f"missing {key}"] = without(key)
    return good, cases


class MalformedOrStaleAnnotationNeverClears(unittest.TestCase):
    def test_every_corruption_degrades_every_listed_safety_field(self):
        good, cases = corruptions()
        self.assertEqual(core.source_enrichment_fields(good), ("contraindications", "precautions"))
        for label, source in cases.items():
            for name, build in BOUNDARIES:
                with self.subTest(case=label, boundary=name):
                    self.assertIsNone(core.source_enrichment_fields(source))
                    offered = build(source)
                    states = offered["safety_metadata_recording"]
                    self.assertNotIn("recorded", states.values())
                    for field in SAFETY:
                        self.assertEqual(states[field], UNREVIEWED)
                        self.assertEqual(offered[field], source[field])  # the stored values are never withheld
                    self.assertEqual(offered["conditions_recording"], UNREVIEWED)

    def test_invalid_annotation_turns_no_other_state_into_a_reviewed_one(self):
        for stored, expected in ((None, "not_recorded"), ([], "not_recorded"),
                                 ([None, "None"], "not_recorded"), (["x"], UNREVIEWED)):
            source = {**base(contraindications=stored, applicable_conditions=None), KEY: {"contract": "?"}}
            for name, build in BOUNDARIES:
                with self.subTest(stored=stored, boundary=name):
                    offered = build(source)
                    self.assertEqual(offered["safety_metadata_recording"]["contraindications"], expected)
                    self.assertNotIn("conditions_recording", offered)  # no condition list is stored

    def test_annotation_naming_a_field_that_lists_no_value_is_invalid(self):
        # A correct digest over a value the annotation cannot describe: null, an empty list, a placeholder, text.
        for stored in (None, [], [None, "None"], "Source statement"):
            source = annotate(base(contraindications=stored), ["contraindications"])
            with self.subTest(stored=stored):
                self.assertIsNone(core.source_enrichment_fields(source))
                states = core.registry_safety_metadata(source)["safety_metadata_recording"]
                self.assertEqual(states, {"contraindications": "not_recorded", "precautions": UNREVIEWED})

    def test_non_json_number_in_an_annotated_value_fails_closed_without_raising(self):
        source = annotate(base(), ["precautions"])
        source["precautions"] = [float("nan")]
        self.assertIsNone(core.source_enrichment_fields(source))
        self.assertNotIn("recorded", core.registry_safety_metadata(source)["safety_metadata_recording"].values())


class HashSnapshotAndCachePreserveTheAnnotation(unittest.TestCase):
    def test_annotation_changes_registry_hash_while_reusing_content_bound_vector_cache(self):
        plain, marked = base(), annotate(base(), ["precautions"])
        a, b = Registry([plain]), Registry([marked])
        self.assertNotEqual(a.content_hash, b.content_hash)
        # Content-bound vector cache: source_enrichment is not part of _doc(), so vectors are reused without re-embedding.
        self.assertEqual(a.vector_cache_hash, b.vector_cache_hash)
        self.assertEqual(a.docs, b.docs)  # the annotation is no part of what is embedded
        self.assertEqual(b.raw_rows[0][KEY], marked[KEY])
        self.assertEqual(Registry([copy.deepcopy(marked)]).content_hash, b.content_hash)

    def test_persisted_snapshot_and_historical_view_keep_the_state(self):
        marked = annotate(base(), ["applicable_conditions", "precautions"])
        with tempfile.TemporaryDirectory() as directory:
            original = Registry([marked], directory)
            original.persist_snapshot()
            path = Path(directory) / f"registry-{original.content_hash}.jsonl"
            self.assertEqual(rows_from_file(path)[0][KEY], marked[KEY])
            # The enrichment is reviewed later: the live registry no longer carries the annotation.
            reviewed = Registry([base(precautions=["Clinician reviewed list"])], directory)
            self.assertEqual(verify_registry(reviewed.raw_rows[0], reviewed)["safety_metadata_recording"]["precautions"],
                             "recorded")
            # A job recorded on the earlier registry is answered from that exact snapshot.
            restored = reviewed.snapshot(original.content_hash)
            self.assertEqual(restored.content_hash, original.content_hash)
            view = _SnapshotView(content_hash=original.content_hash, neutral={},
                                 by_id=_load_verified_snapshot_rows(path, original.content_hash))
            for name, registry in (("Registry.snapshot", restored), ("service snapshot view", view)):
                with self.subTest(source=name):
                    offered = verify_registry(marked, registry)
                    self.assertEqual(offered["safety_metadata_recording"]["precautions"], UNREVIEWED)
                    self.assertEqual(offered["conditions_recording"], UNREVIEWED)

    def test_snapshot_edited_on_disk_never_reads_as_recorded(self):
        marked = annotate(base(), ["precautions"])
        with tempfile.TemporaryDirectory() as directory:
            registry = Registry([marked], directory)
            registry.persist_snapshot()
            path = Path(directory) / f"registry-{registry.content_hash}.jsonl"
            stored = json.loads(path.read_text(encoding="utf-8"))
            stored["precautions"] = ["Edited on disk"]
            edited = Registry([stored])
            self.assertNotEqual(edited.content_hash, registry.content_hash)
            self.assertEqual(verify_registry(stored, edited)["safety_metadata_recording"]["precautions"], UNREVIEWED)

    def test_card_state_survives_a_stored_job_round_trip(self):
        card = author_card(annotate(base(), ["applicable_conditions", "precautions"]))
        replayed = json.loads(json.dumps(card, ensure_ascii=False))
        self.assertEqual(replayed["safety_metadata_recording"]["precautions"], UNREVIEWED)
        self.assertEqual(replayed["conditions_recording"], UNREVIEWED)

    def test_registry_status_counts_annotated_and_invalid_rows(self):
        good, cases = corruptions()
        rows = [good, {**cases["digest wrong"], "exercise_id": "ENRICH_INVALID"},
                base(exercise_id="ENRICH_PLAIN")]
        status = Registry(rows).status()
        self.assertEqual(status["source_enrichment"],
                         {"contract": EXPORT_CONTRACT, "unreviewed_rows": 1, "invalid_rows": 1})
        self.assertEqual(Registry([base()]).status()["source_enrichment"],
                         {"contract": EXPORT_CONTRACT, "unreviewed_rows": 0, "invalid_rows": 0})


class ModelsAreToldWhatTheStateMeans(unittest.TestCase):
    def test_author_and_verify_prompts_define_the_state(self):
        for name, prompt in (("AUTHOR", engine.AUTHOR_SYS), ("VERIFY", engine.VERIFY_SYS)):
            with self.subTest(prompt=name):
                self.assertIn("recorded_source_unreviewed", prompt)
                self.assertIn("conditions_recording", prompt)


@unittest.skipUnless(os.environ.get("V4_TEST_PG_URL"), "V4_TEST_PG_URL not set")
class DirectPostgresCannotDropTheState(unittest.TestCase):
    """The direct loader reads raw columns only. It serves a database only when no enrichment was ever applied."""
    FIELDS = ("exercise_id canonical_name display_name aliases specialty body_region category subcategory "
              "allowed_phases applicable_conditions contraindications precautions safety_level default_sets "
              "default_reps default_hold default_frequency dosage_ranges equipment_needed supervision_level "
              "instructions video_url amount_requirement").split()

    def setUp(self):
        import psycopg
        from psycopg import sql
        from psycopg.conninfo import make_conninfo
        self.sql = sql
        self.schema = "enrichment_test_" + uuid.uuid4().hex
        self.db = psycopg.connect(os.environ["V4_TEST_PG_URL"], autocommit=True)
        self.addCleanup(self.db.close)
        self.db.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(self.schema)))
        self.addCleanup(lambda: self.db.execute(sql.SQL("DROP SCHEMA {} CASCADE").format(sql.Identifier(self.schema))))
        self.url = make_conninfo(os.environ["V4_TEST_PG_URL"], options=f"-c search_path={self.schema}")

    def table(self, name, definition):
        self.db.execute(self.sql.SQL("CREATE TABLE {}.{} ({})").format(
            self.sql.Identifier(self.schema), self.sql.Identifier(name), self.sql.SQL(definition)))

    def library(self, extra=""):
        columns = ", ".join(f"{field} text" for field in self.FIELDS)
        self.table("exercise_library", f"{columns}, is_active boolean, approval_status text{extra}")
        self.db.execute(self.sql.SQL(
            "INSERT INTO {}.exercise_library (exercise_id, is_active, approval_status, precautions) "
            "VALUES ('enriched', true, 'approved', '[\"Source statement\"]')").format(self.sql.Identifier(self.schema)))

    def run_sql(self, statement):
        self.db.execute(self.sql.SQL(statement).format(self.sql.Identifier(self.schema)))

    def test_database_without_any_enrichment_record_is_still_served(self):
        self.library(", updated_by text")
        self.table("audit_logs", "resource_type text, event_type text, success text")
        self.run_sql("INSERT INTO {}.audit_logs VALUES ('exercise_library', 'registry.metadata.reject', 'true')")
        self.assertEqual([r["exercise_id"] for r in rows_from_postgres(self.url, LEGACY)], ["enriched"])

    def test_enrichment_audit_event_is_refused(self):
        self.library()
        self.table("audit_logs", "resource_type text, event_type text, success text")
        self.run_sql("INSERT INTO {}.audit_logs VALUES ('exercise_library', 'registry.source_enrichment', 'true')")
        with self.assertRaisesRegex(RuntimeError, "source-enrichment"):
            rows_from_postgres(self.url, LEGACY)

    def test_enrichment_actor_on_a_row_is_refused_without_an_audit_table(self):
        self.library(", updated_by text")
        self.run_sql("UPDATE {}.exercise_library SET updated_by = 'registry_source_enrichment_v1259'")
        with self.assertRaisesRegex(RuntimeError, "source-enrichment"):
            rows_from_postgres(self.url, LEGACY)

    def test_enrichment_actor_on_a_row_is_refused_when_the_audit_event_is_gone(self):
        self.library(", updated_by text")
        self.table("audit_logs", "resource_type text, event_type text, success text")
        self.run_sql("UPDATE {}.exercise_library SET updated_by = 'registry_source_enrichment_v1259'")
        with self.assertRaisesRegex(RuntimeError, "source-enrichment"):
            rows_from_postgres(self.url, LEGACY)


if __name__ == "__main__":
    unittest.main()
