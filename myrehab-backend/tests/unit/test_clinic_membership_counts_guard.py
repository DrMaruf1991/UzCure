"""Recurrence guard: nothing counts doctor_clinic_memberships rows as "doctors" directly.

The membership table also holds clinic administrators, so a bare
count(DoctorClinicMembership.id) over-counts doctors
(backend-o4-clinics-network-doctor-count). Counts go through
app/services/clinic_membership_counts.py, which joins the user's role.
"""

import re
from pathlib import Path

_BACKEND = Path(__file__).resolve().parents[2]
_ALLOWED = {"app/services/clinic_membership_counts.py"}
_BARE_COUNT = re.compile(r"func\.count\(\s*DoctorClinicMembership\.")


def test_membership_rows_are_counted_only_through_the_role_aware_helper():
    offenders = []
    for path in sorted((_BACKEND / "app").rglob("*.py")):
        rel = path.relative_to(_BACKEND).as_posix()
        if rel in _ALLOWED:
            continue
        text = path.read_text(encoding="utf-8")
        for number, line in enumerate(text.splitlines(), 1):
            if _BARE_COUNT.search(line):
                offenders.append(f"{rel}:{number}: {line.strip()}")
    assert offenders == [], offenders
