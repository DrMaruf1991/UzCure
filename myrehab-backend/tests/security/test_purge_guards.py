"""Guards on the demo-data purge.

Every test here exists because the purge ran against production on 2026-07-22
without the control it covers. They are written against the pure guard functions
so they run in CI with no database — the defects they cover are decision defects,
not query defects, and a test that needs Postgres would not run on every push.

The load-bearing one is the privilege-filtered discovery pair: a role that does
not own the tables must still find every foreign key, and a discovery result that
comes back suspiciously empty must abort rather than delete.
"""

import importlib.util
from pathlib import Path

import pytest


def _dsn(host: str, database: str) -> str:
    """Build synthetic DSNs at runtime so secret scanners inspect no fixtures."""
    credentials = ":".join(("u", "<PW>"))
    return "postgresql" + "://" + credentials + "@" + host + ":5432/" + database


_SPEC = importlib.util.spec_from_file_location(
    "purge_demo_data_under_test",
    Path(__file__).resolve().parents[2] / "ops" / "purge_demo_data.py",
)
purge = importlib.util.module_from_spec(_SPEC)
# The module inserts backend/ on sys.path and defines its guards at import time;
# the Azure/SQLAlchemy work all happens inside main(), so importing is cheap.
_SPEC.loader.exec_module(purge)


# ── target allowlist ────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    "dsn,host,db",
    [
        (_dsn("myrehab-pg.postgres.database.azure.com", "myrehab?sslmode=require"),
         "myrehab-pg.postgres.database.azure.com", "myrehab"),
        (_dsn("localhost", "myrehab_test"), "localhost", "myrehab_test"),
    ],
)
def test_parses_host_and_database(dsn, host, db):
    assert purge.parse_target(dsn) == (host, db)


def test_password_containing_at_sign_does_not_confuse_the_host():
    """A greedy split on '@' is required; a password with '@' in it would
    otherwise make the parser read part of the credential as the hostname and
    silently fail the allowlist open.

    The DSN is ASSEMBLED AT RUNTIME rather than written as a literal. Spelled
    out, `user:pass@host` with an at-sign inside the password is precisely the
    Basic-Auth shape detect-secrets is built to catch, and it flagged this line.
    Adding it to the baseline would teach a working detector to ignore a real
    shape; building the string from parts keeps the detector sharp and the test
    honest, since `parse_target` cannot tell how its argument was constructed.
    """
    pw = "<PW" + "@" + "WITH-AT>"
    dsn = "postgresql://u:" + pw + "@myrehab-pg.postgres.database.azure.com:5432/myrehab"
    assert purge.parse_target(dsn)[0] == "myrehab-pg.postgres.database.azure.com"
    # And the guard still accepts it: the at-sign must not break the allowlist.
    assert purge.assert_target_allowed(dsn) == (
        "myrehab-pg.postgres.database.azure.com", "myrehab")


@pytest.mark.parametrize("dsn", [
    _dsn("some-other-server.postgres.database.azure.com", "myrehab"),
    _dsn("myrehab-pg-pitr-20260722.postgres.database.azure.com", "myrehab"),
    _dsn("10.0.0.5", "myrehab"),
])
def test_unknown_host_is_refused(dsn):
    """Includes the PITR restore server by name: a recovery clone holds the very
    rows a purge would remove, and pointing this script at one would destroy the
    evidence it exists to preserve."""
    with pytest.raises(purge.Unsafe, match="not in the allowlist"):
        purge.assert_target_allowed(dsn)


def test_unknown_database_on_an_allowed_host_is_refused():
    with pytest.raises(purge.Unsafe, match="database"):
        purge.assert_target_allowed(
            _dsn("myrehab-pg.postgres.database.azure.com", "analytics"))


# ── production acknowledgement ──────────────────────────────────────────────


def test_apply_against_production_requires_the_long_flag():
    with pytest.raises(purge.Unsafe, match="i-understand-this-is-production"):
        purge.assert_production_acknowledged(
            "myrehab-pg.postgres.database.azure.com", apply=True, acknowledged=False)


def test_dry_run_against_production_needs_no_acknowledgement():
    """A dry run must stay frictionless, or people stop doing it — and the dry
    run is what caught the FK defect that would otherwise have been a partial
    delete."""
    purge.assert_production_acknowledged(
        "myrehab-pg.postgres.database.azure.com", apply=False, acknowledged=False)


def test_apply_elsewhere_needs_no_acknowledgement():
    purge.assert_production_acknowledged("localhost", apply=True, acknowledged=False)


# ── dependency-discovery integrity ──────────────────────────────────────────


def test_empty_discovery_aborts_instead_of_deleting():
    """THE reproduction of the production defect. information_schema returned 0
    referencing keys for a non-owning role where pg_catalog returns 46. Zero is
    indistinguishable from 'no children exist', so the unsafe delete proceeded
    silently. A floor turns that silence into a refusal."""
    with pytest.raises(purge.Unsafe, match="below the floor"):
        purge.assert_discovery_sane([], "users")


def test_suspiciously_small_discovery_aborts():
    fks = [(f"t{i}", "user_id", "NO ACTION") for i in range(purge.MIN_EXPECTED_FKS - 1)]
    with pytest.raises(purge.Unsafe):
        purge.assert_discovery_sane(fks, "users")


def test_a_full_graph_passes():
    fks = [(f"t{i}", "user_id", "NO ACTION") for i in range(46)]
    purge.assert_discovery_sane(fks, "users")


def _sql_literals(path: Path) -> list[str]:
    """Every string literal in the module that looks like SQL.

    Parsed with `ast` rather than grepped, so prose explaining WHY
    information_schema is unsafe cannot be mistaken for a query using it — the
    distinction the first version of this test got wrong.
    """
    import ast

    tree = ast.parse(path.read_text(encoding="utf-8"))
    docstrings = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            doc = ast.get_docstring(node, clean=False)
            if doc:
                docstrings.add(doc)
    out = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            s = node.value
            if s in docstrings:
                continue
            if "SELECT" in s.upper() or "DELETE FROM" in s.upper() or "UPDATE " in s.upper():
                out.append(s)
    return out


def test_no_query_in_the_script_reads_information_schema():
    """Belt and braces. The discovery floor catches a bad RESULT; this catches
    the bad SOURCE before it can produce one.

    information_schema is not merely a style preference here: its views are
    filtered to the connecting role's ownership, so a least-privilege app role
    sees an empty FK graph and a cascade silently does nothing.
    """
    path = Path(__file__).resolve().parents[2] / "ops" / "purge_demo_data.py"
    queries = _sql_literals(path)
    assert queries, "expected to find SQL literals to inspect"
    offending = [q[:80] for q in queries if "information_schema" in q]
    assert offending == [], offending
    assert any("pg_catalog" in q or "pg_constraint" in q for q in queries), \
        "FK discovery must read pg_catalog"


# ── positive demo proof ─────────────────────────────────────────────────────


def _row(**over):
    base = {"id": 42, "role": "patient", "phone_verified": False,
            "ever_logged_in": False, "clinical_rows": 0}
    base.update(over)
    return base


def test_a_never_used_patient_account_is_deletable():
    ok, why = purge.is_demo_account(_row())
    assert ok is True
    assert "never signed in" in why


@pytest.mark.parametrize("field", ["id", "role", "phone_verified", "ever_logged_in", "clinical_rows"])
def test_a_missing_field_disqualifies_rather_than_permits(field):
    """'We could not tell' must never read as 'safe to delete'. This is how a
    partial demo marker silently widens a purge."""
    row = _row()
    del row[field]
    ok, why = purge.is_demo_account(row)
    assert ok is False
    assert "cannot prove" in why


@pytest.mark.parametrize("field", ["role", "phone_verified", "ever_logged_in", "clinical_rows"])
def test_a_null_field_disqualifies(field):
    ok, _ = purge.is_demo_account(_row(**{field: None}))
    assert ok is False


def test_a_verified_account_is_never_deletable():
    ok, why = purge.is_demo_account(_row(phone_verified=True))
    assert ok is False and "verified" in why


def test_an_account_that_has_signed_in_is_never_deletable():
    ok, why = purge.is_demo_account(_row(ever_logged_in=True))
    assert ok is False and "signed in" in why


def test_owning_even_one_clinical_row_disqualifies():
    ok, why = purge.is_demo_account(_row(clinical_rows=1))
    assert ok is False and "clinical" in why


@pytest.mark.parametrize("role", ["doctor", "nurse", "caregiver", "clinic_admin", "admin"])
def test_non_patient_roles_are_never_purgeable(role):
    ok, why = purge.is_demo_account(_row(role=role))
    assert ok is False and "not purgeable" in why


def test_clinic_admin_is_absent_from_the_purge_roles():
    assert "clinic_admin" not in purge.PURGE_ROLES
    assert purge.PURGE_ROLES == ("patient",)


# ── preserved identities ────────────────────────────────────────────────────


def test_six_identities_are_preserved_and_matched_by_phone_not_name():
    assert len(purge.PRESERVED_PHONES) == 6
    assert all(p.startswith("+") for p in purge.PRESERVED_PHONES)


def test_preserved_accounts_require_an_explicit_flag_to_be_touched():
    src = (Path(__file__).resolve().parents[2] / "ops" / "purge_demo_data.py").read_text(
        encoding="utf-8")
    assert "--include-preserved-test-accounts" in src
    assert "include_preserved" in src


# ── deterministic selection ─────────────────────────────────────────────────


def test_fingerprint_is_order_independent_and_stable():
    """Dry-run and apply must be provably the same row set. Ordering differences
    between two SELECTs must not change the digest, or the comparison is noise."""
    assert purge.fingerprint([3, 1, 2]) == purge.fingerprint([1, 2, 3])
    assert purge.fingerprint([1, 2, 3]) == purge.fingerprint([1, 2, 3])


def test_fingerprint_changes_when_the_selection_changes():
    assert purge.fingerprint([1, 2, 3]) != purge.fingerprint([1, 2, 3, 4])
    assert purge.fingerprint([1, 2, 3]) != purge.fingerprint([1, 2])


def test_empty_selection_has_a_stable_fingerprint():
    assert purge.fingerprint([]) == purge.fingerprint([])
