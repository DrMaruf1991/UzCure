"""The release gate report: artifacts are hashed, gates run in the mandated
order, and a PostgreSQL gate whose PostgreSQL tests skipped is not green.

Fix round 1: the audit is inverted. Every skip fails the gate unless its
reason is on the explicit ALLOWLIST (gate_report.ALLOWLIST); a regex naming
known-bad wording missed real skips already in the repo (pgvector, "requires
a superuser", "not migrated", "cannot reach the test database" — see
p4-t3-review.md), and a fixed list of substrings has the same blind spot.
Default-fail closes it: an unrecognized skip reason is now a gate failure by
construction, not a maintenance debt on a growing regex.

Fix round 2: dropped the "signing key unavailable in this environment"
allowlist entry. The audit-chain signing test is a tamper-evidence security
check; gate 5 must run it with a throwaway signing key (P4-T1 runner), never
allow it to skip.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from ops.gates import gate_report

_JUNIT = """<?xml version="1.0" encoding="utf-8"?>
<testsuites><testsuite name="pytest" tests="4" skipped="3">
<testcase classname="tests.migrations.test_schema_drift_gate" name="test_drift"><skipped type="pytest.skip" message="cannot CREATE DATABASE for drift gate: permission denied">s</skipped></testcase>
<testcase classname="tests.features.plan_generation.api.test_approval" name="test_approve"><skipped type="pytest.skip" message="approval tests require Postgres">s</skipped></testcase>
<testcase classname="tests.bench.test_replay_clinical_content" name="test_replay"><skipped type="pytest.skip" message="set UZCURE_REPLAY_DIR to a directory of forensic records (PHI, outside the repo)">s</skipped></testcase>
<testcase classname="tests.api.test_ok" name="test_ok"/>
</testsuite></testsuites>
"""


def _junit(tmp_path: Path, text: str = _JUNIT) -> Path:
    path = tmp_path / "5a-postgres.xml"
    path.write_text(text, encoding="utf-8")
    return path


def _skip_junit(tmp_path: Path, message: str, name: str = "gate.xml") -> Path:
    """A minimal one-testcase junit file whose single test skipped with `message`."""
    xml = f"""<?xml version="1.0" encoding="utf-8"?>
<testsuites><testsuite name="pytest" tests="1" skipped="1">
<testcase classname="tests.x" name="test_x"><skipped type="pytest.skip" message="{message}">s</skipped></testcase>
</testsuite></testsuites>
"""
    path = tmp_path / name
    path.write_text(xml, encoding="utf-8")
    return path


def test_a_skip_for_want_of_postgres_is_named_with_its_reason(tmp_path: Path) -> None:
    # The replay skip is real, allowlisted, non-PG fixture text and stays out
    # of the reported failures; the other two are not on the allowlist and
    # are reported, same as before the fix.
    assert gate_report.pg_skip_reasons([_junit(tmp_path)]) == [
        "tests.migrations.test_schema_drift_gate::test_drift: "
        "cannot CREATE DATABASE for drift gate: permission denied",
        "tests.features.plan_generation.api.test_approval::test_approve: "
        "approval tests require Postgres",
    ]


def test_the_postgres_gate_fails_when_a_postgres_test_skipped(tmp_path: Path, capsys) -> None:
    assert gate_report.main(["pg-skips", str(_junit(tmp_path))]) == 1
    assert "approval tests require Postgres" in capsys.readouterr().out


@pytest.mark.parametrize(
    "message",
    [
        # The four reasons the review found missing from the old PG_SKIP regex,
        # already present in exactly the directories gate 5 scans.
        "cannot reach the test database: connection refused",
        "transactional SET ROLE proof requires a superuser test connection",
        "assignment_guard_stats not migrated in this database",
        "some skip reason nobody has written an allowlist entry for yet",
        # Round 2: the audit-chain signing test is a tamper-evidence security
        # check, not an environment gap gate 5 may wave through — it must run
        # with a throwaway signing key, never skip.
        "signing key unavailable in this environment",
    ],
)
def test_an_unrecognized_skip_fails_the_audit(tmp_path: Path, message: str) -> None:
    assert gate_report.main(["pg-skips", str(_skip_junit(tmp_path, message))]) == 1


def test_a_skip_on_the_allowlist_passes_and_is_listed_as_known(tmp_path: Path, capsys) -> None:
    path = _skip_junit(tmp_path, "pgvector not available: extension 'vector' is not available")
    assert gate_report.main(["pg-skips", str(path)]) == 0
    out = capsys.readouterr().out
    assert "Known skips" in out
    assert "pgvector not available" in out
    assert "postgres:16" in out  # the allowlist entry's justification


def test_a_missing_junit_file_gives_a_clean_error_not_a_traceback(tmp_path: Path, capsys) -> None:
    missing = tmp_path / "does-not-exist.xml"
    assert gate_report.main(["pg-skips", str(missing)]) == 2
    err = capsys.readouterr().err
    assert "does-not-exist.xml" in err
    assert "Traceback" not in err


def test_a_malformed_junit_file_gives_a_clean_error_not_a_traceback(tmp_path: Path, capsys) -> None:
    bad = tmp_path / "bad.xml"
    bad.write_text("this is not xml", encoding="utf-8")
    assert gate_report.main(["pg-skips", str(bad)]) == 2
    err = capsys.readouterr().err
    assert "bad.xml" in err
    assert "Traceback" not in err
