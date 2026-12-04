"""Pure negatives for the PG oracle; no database or application import."""
from datetime import datetime, timedelta, timezone
import importlib.util
from pathlib import Path
import unittest


spec = importlib.util.spec_from_file_location(
    "usage_window_pg_oracle",
    Path(__file__).resolve().parents[1] / "integration/test_identity_and_hot_polls_pg.py",
)
oracle = importlib.util.module_from_spec(spec)
spec.loader.exec_module(oracle)


class UsageWindowOracleTests(unittest.TestCase):
    def scan(self, **changes):
        before = datetime(2026, 10, 13, 10, tzinfo=timezone.utc)
        after = before + timedelta(seconds=1)
        sql = ("SELECT DISTINCT plan_generation_calls.job_id FROM plan_generation_calls "
               "WHERE plan_generation_calls.started_at >= %(started_at_1)s LIMIT %(param_1)s")
        params = {"started_at_1": before - timedelta(hours=11), "param_1": 7}
        params.update(changes)
        return sql, params, before, after

    def test_actual_requested_cutoff_and_limit_are_accepted(self):
        oracle._assert_usage_scan(*self.scan(), window_hours=11, limit=7)

    def test_missing_actual_cutoff_is_refused(self):
        sql, params, before, after = self.scan()
        sql = sql.replace("plan_generation_calls.started_at >= %(started_at_1)s", "TRUE")
        with self.assertRaisesRegex(AssertionError, "cutoff"):
            oracle._assert_usage_scan(sql, params, before, after, window_hours=11, limit=7)

    def test_default_window_wrong_limit_and_naive_clock_are_refused(self):
        before = self.scan()[2]
        for changes in ({"started_at_1": before - timedelta(hours=48)}, {"param_1": 20},
                        {"started_at_1": before.replace(tzinfo=None) - timedelta(hours=11)}):
            with self.subTest(changes=changes), self.assertRaises(AssertionError):
                oracle._assert_usage_scan(*self.scan(**changes), window_hours=11, limit=7)

    def index(self):
        return {"schema_name": "public", "table_name": "plan_generation_calls",
                "index_name": "ix_plan_calls_started_at", "access_method": "btree",
                "valid": True, "ready": True, "key_columns": ["started_at"],
                "predicate": None, "expressions": None}

    def test_actual_unconditional_started_at_index_is_accepted(self):
        oracle._assert_usage_index(self.index())

    def test_missing_invalid_foreign_partial_expression_and_wrong_key_indexes_are_refused(self):
        negatives = [None] + [{**self.index(), **changes} for changes in (
            {"valid": False}, {"ready": False}, {"schema_name": "foreign"},
            {"table_name": "other"}, {"access_method": "hash"}, {"key_columns": ["job_id", "started_at"]},
            {"predicate": "outcome = 'completed'"}, {"expressions": "date(started_at)"})]
        for row in negatives:
            with self.subTest(row=row), self.assertRaises(AssertionError):
                oracle._assert_usage_index(row)

    def test_relation_visits_account_for_filter_recheck_and_loops_without_worker_double_count(self):
        plan = {"Node Type": "Limit", "Actual Rows": 7, "Actual Loops": 1, "Plans": [
            {"Node Type": "Gather", "Actual Rows": 99, "Actual Loops": 1, "Plans": [
                {"Node Type": "Parallel Seq Scan", "Relation Name": "plan_generation_calls",
                 "Actual Rows": 20, "Rows Removed by Filter": 10, "Rows Removed by Index Recheck": 2,
                 "Actual Loops": 3, "Workers": [{"Actual Rows": 20, "Actual Loops": 1}]}]},
            {"Node Type": "Index Scan", "Relation Name": "plan_generation_jobs",
             "Actual Rows": 100000, "Actual Loops": 1}]}
        self.assertEqual(oracle._usage_call_visits(plan), 96)
        oracle._assert_usage_work(plan, baseline_calls=0, recent_calls=102)

    def test_history_scan_and_missing_actual_instrumentation_are_refused(self):
        for plan in ({"Relation Name": "plan_generation_calls", "Actual Rows": 102,
                      "Actual Loops": 1, "Rows Removed by Filter": 100002},
                     {"Relation Name": "plan_generation_calls"},
                     {"Node Type": "Result", "Actual Rows": 0, "Actual Loops": 1}):
            with self.subTest(plan=plan), self.assertRaises(AssertionError):
                oracle._assert_usage_work(plan, baseline_calls=0, recent_calls=102)


if __name__ == "__main__":
    unittest.main()
