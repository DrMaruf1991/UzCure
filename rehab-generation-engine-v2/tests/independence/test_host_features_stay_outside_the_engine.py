"""Host features the language / clinical-data guards exempt never reach the generation engine (B2B).

The assembled backend overlays this tree onto the host backend, whose doctor evidence feed, MyHub and
patient medication reminders import these modules (lead review 2026-10-05: myrehab-backend
app/api/endpoints/eb_feed.py, admin.py, clinic_admin.py, patient_medications.py, patient_settings.py,
plan_save.py; app/services/notification_jobs.py, myhub_scope.py, doctor_specialty.py,
clinical_case_generation_service.py; app/workers/education_news_worker.py; app/models/eb_notification.py).
They are kept byte-identical to main 39ef600 and exempted keyed (file, symbol). What makes the
exemption honest is this test: no module under app/features/plan_generation imports the feed modules,
and none calls the host's label reader (prescription_time word tables, medication_schedule).
"""

import ast
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
ENGINE = ROOT / "app/features/plan_generation"

FEED_MODULES = {"app.services.eb_ingestion_service", "app.services.specialty_domains",
                "app.services.doctor_specialty"}
LABEL_READER = {"daily_dose_count", "exact_cadence", "as_needed", "explicit_open_course", "exact_clock_list",
                "NUMERALS", "resolve_dose_times", "medication_runs_on", "medication_is_as_needed",
                "medication_slots_on", "medication_schedule_requires_configuration",
                "medication_course_requires_configuration", "configure_medication_schedule"}


def _imports():
    for path in sorted(ENGINE.rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        rel = path.relative_to(ROOT).as_posix()
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and node.module:
                yield rel, node.module, [a.name for a in node.names]
            elif isinstance(node, ast.Import):
                for alias in node.names:
                    yield rel, alias.name, []


def test_no_engine_module_imports_a_host_feed_module():
    found = [f"{rel}: {module}" for rel, module, _ in _imports() if module in FEED_MODULES]
    assert found == []


def test_no_engine_module_imports_the_host_label_reader():
    found = [
        f"{rel}: {module}.{name}"
        for rel, module, names in _imports()
        if module in {"app.services.prescription_time", "app.services.medication_schedule"}
        for name in names
        if name in LABEL_READER
    ]
    found += [f"{rel}: import {module}" for rel, module, names in _imports()
              if module in {"app.services.prescription_time", "app.services.medication_schedule"} and not names]
    assert found == []
