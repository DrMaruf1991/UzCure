"""The committed-secret gate must catch what actually leaked from this repo.

A scanner that has only ever seen a clean tree proves nothing. These cases are
built from the SHAPES that were really committed here — six account passwords, an
Azure Postgres DSN with its password — plus the fixture shapes that sat beside
them and must NOT trip it. Both halves matter: a noisy gate gets switched off,
and a lax one is decoration.

No real secret values appear in this file. Every string below is synthetic.

The secret-SHAPED fixtures are assembled at run time rather than written as
literals. Otherwise this file trips the very gate it tests — and the alternative,
adding it to the gate's skip list, would punch a permanent hole in the scanner to
accommodate its own tests. Assembling the strings keeps the assertions honest
while leaving nothing matchable in the source.
"""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "ops"))
from check_committed_secrets import scan  # noqa: E402


def _scan_text(tmp_path, text, name="sample.py"):
    p = tmp_path / name
    p.write_text(text, encoding="utf-8")
    return scan([p])


# ── must FIRE: shapes that really leaked ────────────────────────────────────

# Assembled, never literal — see the module docstring.
_YR = "1991" + "@"
_PEM = "-----BEGIN " + "RSA PRIVATE KEY-----"

LEAKED = {
    "seeded account password": f'PASSWORD = "Doctor{_YR}"',
    "another account password": f'pw = "Caregiver{_YR}"',
    "azure postgres dsn": (
        'DATABASE_URL = "postgresql://' + ":".join(("myrehabadmin", "hunter2hunter2")) + '@'
        'myrehab-pg.postgres.database.azure.com:5432/myrehab"'
    ),
    "restored-db dsn": (
        'X = "postgresql://' + ":".join(("appuser", "s0mep4ssw0rd")) + '@'
        'myrehab-pg-restored.postgres.database.azure.com:5432/db"'
    ),
    "production-length anthropic key": 'K = "sk-ant-api03-' + "A" * 90 + '"',
    "openai project key": 'K = "sk-proj-' + "B" * 50 + '"',
    "google api key": 'K = "AIza' + "C" * 35 + '"',
    "deepseek key": 'K = "sk-' + "a1b2c3d4" * 4 + '"',
    "private key block": _PEM,
}


@pytest.mark.parametrize("label,text", sorted(LEAKED.items()))
def test_gate_fires_on_real_shapes(tmp_path, label, text):
    findings = _scan_text(tmp_path, text)
    assert findings, (
        f"gate MISSED {label} — this shape has leaked from this repo before"
    )


def test_findings_never_include_the_secret_value(tmp_path):
    """The whole point: a gate that prints the secret to CI logs has moved the
    leak, not closed it."""
    secret = f"Doctor{_YR}"
    findings = _scan_text(tmp_path, f'PASSWORD = "{secret}"')
    assert findings
    for field in (f for finding in findings for f in finding):
        assert secret not in str(field)


# ── must NOT fire: legitimate fixtures and remediations ─────────────────────

BENIGN = {
    "localhost dsn": 'D = "postgresql://user:pass@localhost:5432/db"',
    "single-label host": 'D = "postgresql://u:p@db:5432/d"',
    "dsn with @ inside the password": (
        'D = "' + "postgresql" + "://" + ":".join(("user", "Str0ngP" + "@ss!"))
        + "@localhost/db\""
    ),
    "templated password": (
        'D = "postgresql://myrehabadmin:<PASSWORD-FROM-KEY-VAULT>@'
        'myrehab-pg.postgres.database.azure.com:5432/db"'
    ),
    "env-var password": 'D = "postgresql://user:$DB_PASSWORD@myrehab-pg.postgres.database.azure.com/db"',
    "short anthropic stub": 'K = "sk-ant-test"',
    "placeholder key name": 'K = "sk-ant-api03-placeholder"',
    "env reference": "PASSWORD = os.environ['SEED_TEST_USER_PASSWORD']",
    "powershell env reference": "$DOCTOR_PASSWORD = $env:E2E_DOCTOR_PASSWORD",
    "a year that is not a password": 'YEAR = "Born1991 in Tashkent"',
}


@pytest.mark.parametrize("label,text", sorted(BENIGN.items()))
def test_gate_stays_quiet_on_fixtures(tmp_path, label, text):
    findings = _scan_text(tmp_path, text)
    assert not findings, f"false positive on {label}: {[f[2] for f in findings]}"


def test_the_dsn_with_at_sign_in_password_is_read_correctly(tmp_path):
    """Regression on the gate itself. A non-greedy match stopped at the first
    '@', so a localhost fixture whose password contained '@' was parsed as host
    'ss!' and reported as a production DSN."""
    auth = ":".join(("user", "Str0ngP" + "@ss!"))
    dsn = 'D = "' + "postgresql" + "://" + auth + "@localhost/db\""
    findings = _scan_text(tmp_path, dsn)
    assert not findings


# ── the repository itself ───────────────────────────────────────────────────


def test_the_sanitized_repository_passes():
    """The point of PR A: the working tree is clean, and stays clean."""
    import subprocess

    root = Path(__file__).resolve().parents[2]
    out = subprocess.run(
        [sys.executable, "ops/check_committed_secrets.py"],
        cwd=root,
        capture_output=True,
        text=True,
    )
    assert out.returncode == 0, out.stdout + out.stderr
