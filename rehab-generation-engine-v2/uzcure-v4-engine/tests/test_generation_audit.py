"""Real PostgreSQL audit contract; apply sql/001 and sql/002 to a disposable DB first."""
import os
import unittest
import uuid

URL = os.environ.get("V4_TEST_PG_URL")


@unittest.skipUnless(URL, "V4_TEST_PG_URL not set")
class GenerationAuditTest(unittest.TestCase):
    def test_job_changes_are_atomic_and_history_is_append_only(self):
        import psycopg
        from psycopg.types.json import Jsonb

        key = uuid.uuid4().hex
        result = {"case": "synthetic audit test", "steps": [{"name": "ASSESS"}],
                  "engine_version": "test", "plan": {"synthetic": True}}
        with psycopg.connect(URL) as db:
            try:
                db.execute("INSERT INTO uzcure_v4_jobs(id,request_key,status,engine_version,result) "
                           "VALUES (%s,%s,'running','test',%s)", (key, key, Jsonb(result)))
                db.execute("UPDATE uzcure_v4_jobs SET status='done' WHERE id=%s", (key,))
                db.execute("DELETE FROM uzcure_v4_jobs WHERE id=%s", (key,))
                rows = db.execute("SELECT operation,job_status,artifact_sha256,evidence FROM "
                                  "uzcure_generation_audit.events WHERE job_id=%s ORDER BY sequence", (key,)).fetchall()
                self.assertEqual([(r[0], r[1]) for r in rows],
                                 [("INSERT", "running"), ("UPDATE", "done"), ("DELETE", "done")])
                expected = db.execute("SELECT encode(sha256(convert_to(%s::jsonb::text,'UTF8')),'hex')",
                                      (Jsonb(result),)).fetchone()[0]
                self.assertTrue(all(r[2] == expected for r in rows))
                self.assertTrue(all(r[3]["step_count"] == 1 for r in rows))
                self.assertTrue(all("synthetic audit test" not in str(r[3]) for r in rows))
                for statement in (
                    "UPDATE uzcure_generation_audit.events SET stage='tampered' WHERE job_id=%s",
                    "DELETE FROM uzcure_generation_audit.events WHERE job_id=%s",
                    "TRUNCATE uzcure_generation_audit.events",
                ):
                    with self.subTest(statement=statement):
                        with self.assertRaises(psycopg.errors.ObjectNotInPrerequisiteState):
                            with db.transaction():
                                db.execute(statement, (key,) if '%s' in statement else None)
                self.assertEqual(db.execute("SELECT count(*) FROM uzcure_generation_audit.events "
                                            "WHERE job_id=%s", (key,)).fetchone()[0], 3)
            finally:
                db.rollback()
            self.assertEqual(db.execute("SELECT count(*) FROM uzcure_generation_audit.events "
                                        "WHERE job_id=%s", (key,)).fetchone()[0], 0)

