"""Recurrence guard for the clinic-timezone class (#219, #220, #221).

date.today() resolves to the SERVER's timezone — UTC in production — so it rolls
the calendar day over at 05:00 Tashkent instead of midnight. Using it for a
clinic-facing day boundary is exactly what made patients see yesterday's exercise
tasks before 5am, misdated their check-ins, and gave doctors wrong-day adherence
counts.

Those files were converted to app.core.clinic_time.clinic_today(). This test scans
them and FAILS if any reintroduces a raw ``date.today()`` day boundary, so the
class cannot silently return. New clinic-facing "today" code must call
clinic_today(); genuine UTC-timestamp work must use datetime.now(timezone.utc).
"""

import re
from pathlib import Path

# Files whose "today" is a CLINIC-facing calendar-day boundary (patient/doctor
# task, plan-window, streak, check-in, adherence). A raw date.today() here is a bug.
CLINIC_DAY_FILES = [
    "app/services/plan_slicer.py",
    "app/services/task_scheduler.py",
    "app/services/task_service.py",
    "app/services/notification_contextual.py",
    "app/api/endpoints/patient_progress.py",
    "app/api/endpoints/today_tasks.py",
    "app/api/endpoints/patient_symptoms.py",
    "app/api/endpoints/patient_vitals.py",
    "app/api/endpoints/checkin.py",
    "app/api/endpoints/sessions.py",
    "app/api/endpoints/doctor/patients.py",
    "app/api/endpoints/doctor/patient_journey.py",
    "app/api/endpoints/doctor/dashboard.py",
    "app/api/endpoints/doctor_analytics.py",
    "app/api/endpoints/doctor_workload.py",
    # Monthly revenue series (backend-o4-analytics-week-starts-timezone).
    "app/api/endpoints/doctor/revenue.py",
]

_DATE_TODAY = re.compile(r"\bdate\.today\s*\(\s*\)")

_BACKEND = Path(__file__).resolve().parents[2]


def test_clinic_files_exist():
    # If a guarded file is renamed/removed the guard must be updated deliberately,
    # not silently pass by scanning a missing file.
    missing = [rel for rel in CLINIC_DAY_FILES if not (_BACKEND / rel).is_file()]
    assert not missing, f"guarded clinic-time files missing (update the list): {missing}"


def test_clinic_paths_use_clinic_today_not_date_today():
    offenders = []
    for rel in CLINIC_DAY_FILES:
        text = (_BACKEND / rel).read_text(encoding="utf-8")
        for i, line in enumerate(text.splitlines(), 1):
            stripped = line.lstrip()
            if stripped.startswith("#"):  # skip comments/docs
                continue
            if _DATE_TODAY.search(line):
                offenders.append(f"{rel}:{i}: {line.strip()}")
    assert not offenders, (
        "Clinic-facing day-boundary code must call clinic_today() "
        "(app.core.clinic_time), not date.today() (server/UTC). "
        "See #219/#220/#221. Offenders:\n  " + "\n  ".join(offenders)
    )
