"""Replay PostgreSQL's actual text-concatenated boolean output into the shell gate."""
import os
from pathlib import Path
import re
import shutil
import subprocess

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / 'release-prod-orchestrate.sh'
# Exact read-only production query output; no table rows or credentials.
CAPTURE = ('RO_CFG=default_transaction_read_only=on\nRO_AUDIT=false\n'
           'RO_EX_SEL=true\nRO_WRITABLE=0\nRECEIPTS_TABLE=<absent>\n')


def probe(tmp_path, capture=CAPTURE, receipt='absent', direct='t'):
    function = re.search(r'^verify_ro_grants\(\) \{\n.*?^\}',
                         SCRIPT.read_text(encoding='utf-8'), re.M | re.S).group()
    (tmp_path / 'capture').write_bytes(capture.encode())
    shell = os.environ.get('TEST_BASH') or shutil.which('bash')
    assert shell, 'Bash required; no skipped release gate'
    code = ('set -euo pipefail\nsay() { echo "$*"; }\n'
            'psql_ro_stdin() { cat >/dev/null; cat capture; }\n'
            'psql_ro() { printf "%s\\n" "$DIRECT"; }\n' + function +
            '\nverify_ro_grants "$RECEIPT"\n')
    result = subprocess.run([shell, '--noprofile', '--norc', '-s'], input=code.encode(),
                            cwd=tmp_path, env=dict(os.environ, DIRECT=direct, RECEIPT=receipt),
                            capture_output=True, timeout=15)
    return result.returncode


def test_actual_postgres_concatenated_boolean_capture_passes(tmp_path):
    assert probe(tmp_path) == 0


@pytest.mark.parametrize('old,new', [
    ('RO_AUDIT=false', 'RO_AUDIT=true'),
    ('RO_EX_SEL=true', 'RO_EX_SEL=false'),
    ('RO_AUDIT=false', 'RO_AUDIT=garbage'),
    ('RO_EX_SEL=true', 'RO_EX_SEL='),
    ('RO_AUDIT=false', ''),
    ('RO_WRITABLE=0', 'RO_WRITABLE=1'),
    ('default_transaction_read_only=on', 'default_transaction_read_only=off'),
])
def test_unsafe_or_malformed_grants_fail(tmp_path, old, new):
    assert probe(tmp_path, CAPTURE.replace(old, new)) != 0


@pytest.mark.parametrize('direct,ok', [('t', True), ('f', False), ('true', False), ('', False)])
def test_receipt_standalone_boolean_keeps_psql_t_f_contract(tmp_path, direct, ok):
    capture = CAPTURE.replace('<absent>', 'exercise_registry_dose_receipts')
    assert (probe(tmp_path, capture, 'present', direct) == 0) == ok
