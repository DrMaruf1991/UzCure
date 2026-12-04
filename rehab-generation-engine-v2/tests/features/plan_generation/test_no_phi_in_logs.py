"""PHI no-log invariant (Step 30).

Grep every plan_v2 source file for log statements that touch PHI fields.
Allowed: log statements that pass scalar non-PHI keys (job_id, doctor_id,
clinic_id, patient_id (numeric), tokens, latency, model). Forbidden: any
log line that references decrypted name, phone, case_history_text, etc.
by direct attribute access.
"""

from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3] / "app" / "features" / "plan_generation"

# Patterns that — if found inside a logger call — break the PHI contract.
_FORBIDDEN_PATTERNS = (
    re.compile(r"logger\..*\.case_history_text\b"),
    re.compile(r"logger\..*\.display_name\b"),
    re.compile(r"logger\..*\.phone\b"),
    re.compile(r"logger\..*\.medication_name\b"),
    re.compile(r"logger\..*\.allergen\b"),
    re.compile(r"logger\..*\.diagnosis_text\b"),
    re.compile(r"logger\..*patient_name=\b"),  # explicit kwarg with PHI
)


def _all_python_files() -> list[Path]:
    return [p for p in ROOT.rglob("*.py") if "__pycache__" not in p.parts]


def test_the_scan_reads_the_plan_generation_sources():
    # A wrong ROOT scans nothing and passes whatever the loggers do.
    assert len(_all_python_files()) > 50, ROOT


def test_no_phi_attribute_access_in_logger_calls():
    offenders: list[str] = []
    for path in _all_python_files():
        text = path.read_text(encoding="utf-8")
        for line_no, line in enumerate(text.split("\n"), start=1):
            stripped = line.strip()
            if stripped.startswith("#"):
                continue
            for pat in _FORBIDDEN_PATTERNS:
                if pat.search(stripped):
                    offenders.append(f"{path.name}:{line_no}: {stripped[:120]}")
    assert not offenders, "PHI in log statements:\n" + "\n".join(offenders)
