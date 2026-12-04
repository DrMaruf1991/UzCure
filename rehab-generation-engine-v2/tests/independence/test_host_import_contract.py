"""Every name a host module imports from a module this engine carries still exists here.

The assembled backend lays this repository over the host; host files this repository does not carry keep
importing from the shared modules it rewrites. host-integration/host_import_contract.json records those names
(scripts/build_host_import_contract.py, from the host checkout). Removing one breaks a host path that v2's own
suite never runs (measured: cached_evidence_store.bulk_ingest_common_conditions, host
admin_evidence_cache.py:69 / background_scheduler.py:495). Checked statically: a module-level def, class,
assignment or import binding of the name.
"""
import ast
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
CONTRACT = ROOT / "host-integration" / "host_import_contract.json"


def _bound_names(path: Path) -> set[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    names: set[str] = set()
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            names.add(node.name)
        elif isinstance(node, (ast.Assign, ast.AnnAssign)):
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            for target in targets:
                for sub in ast.walk(target):
                    if isinstance(sub, ast.Name):
                        names.add(sub.id)
        elif isinstance(node, (ast.Import, ast.ImportFrom)):
            names.update((alias.asname or alias.name).split(".")[0] for alias in node.names)
        elif isinstance(node, (ast.If, ast.Try)):
            for sub in ast.walk(node):
                if isinstance(sub, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                    names.add(sub.name)
                elif isinstance(sub, (ast.Import, ast.ImportFrom)):
                    names.update((a.asname or a.name).split(".")[0] for a in sub.names)
                elif isinstance(sub, ast.Assign):
                    names.update(t.id for t in sub.targets if isinstance(t, ast.Name))
    return names


def _runs_as_main(path: Path) -> bool:
    for node in ast.parse(path.read_text(encoding="utf-8")).body:
        if isinstance(node, ast.If) and ast.unparse(node.test).replace("'", '"') == '__name__ == "__main__"':
            return True
    return False


def _module_path(module: str) -> Path | None:
    base = ROOT / module.replace(".", "/")
    for candidate in (base.with_suffix(".py"), base / "__init__.py"):
        if candidate.exists():
            return candidate
    return None


def test_every_host_imported_name_still_exists():
    contract = json.loads(CONTRACT.read_text(encoding="utf-8"))
    missing = []
    for module, names in contract.items():
        path = _module_path(module)
        if path is None:
            missing.extend(f"{module} (module gone) <- {site}" for site in names.values())
            continue
        if path.name == "__init__.py":
            # A package may expose submodules as attributes: a submodule file counts as bound.
            bound = _bound_names(path) | {p.stem for p in path.parent.glob("*.py")} | {
                p.name for p in path.parent.iterdir() if p.is_dir()}
        else:
            bound = _bound_names(path)
        if _runs_as_main(path):
            # "main" records a `python -m` run (scripts/build_host_import_contract.py): a module with an
            # `if __name__ == "__main__":` block satisfies it as well as one defining main() (start.sh runs
            # real_api_gate that way since host 8e951624).
            bound = bound | {"main"}
        missing.extend(f"{module}.{name} <- {site}" for name, site in names.items() if name not in bound)
    assert missing == [], f"{len(missing)} host import(s) would break in the assembled backend:\n" + "\n".join(missing)


HOST_ONLY = {
    "app.domain.exercise_frequency": "host plan_exercises.py:21 (frequency text on a manual draft)",
    "app.services.cached_evidence_store.bulk_ingest_common_conditions": "host weekly pre-ingest (EV-10/OM-58)",
    "app.services.exercise_schedule.parse_days_per_week": "host re-export for plan_exercises.py:21",
    # B2B: host features kept byte-identical; the engine reads only the structured timing readers.
    "app.services.eb_ingestion_service": "host doctor evidence feed / MyHub (eb_feed.py, admin.py, clinic_admin.py, notification_jobs.py, myhub_scope.py, education_news_worker.py); owner scope postponed",
    "app.services.specialty_domains": "host doctor evidence feed / MyHub (eb_feed.py, admin.py, clinic_admin.py, notification_jobs.py, myhub_scope.py, education_news_worker.py); owner scope postponed",
    "app.services.doctor_specialty": "host doctor evidence feed / MyHub (eb_feed.py, admin.py, clinic_admin.py, notification_jobs.py, myhub_scope.py, education_news_worker.py); owner scope postponed",
    "app.services.prescription_time.daily_dose_count": "host medication reminders for existing doctor-entered labels (patient_medications.py, patient_settings.py, plan_save.py, reminder jobs)",
    "app.services.prescription_time.exact_cadence": "host medication reminders for existing doctor-entered labels (patient_medications.py, patient_settings.py, plan_save.py, reminder jobs)",
    "app.services.prescription_time.as_needed": "host medication reminders for existing doctor-entered labels (patient_medications.py, patient_settings.py, plan_save.py, reminder jobs)",
    "app.services.prescription_time.explicit_open_course": "host medication reminders for existing doctor-entered labels (patient_medications.py, patient_settings.py, plan_save.py, reminder jobs)",
    "app.services.prescription_time.exact_clock_list": "host medication reminders for existing doctor-entered labels (patient_medications.py, patient_settings.py, plan_save.py, reminder jobs)",
    "app.services.prescription_time.NUMERALS": "host medication reminders for existing doctor-entered labels (patient_medications.py, patient_settings.py, plan_save.py, reminder jobs)",
    "app.services.medication_schedule.resolve_dose_times": "host medication reminders for existing doctor-entered labels (patient_medications.py, patient_settings.py, plan_save.py, reminder jobs)",
    "app.services.medication_schedule.medication_runs_on": "host medication reminders for existing doctor-entered labels (patient_medications.py, patient_settings.py, plan_save.py, reminder jobs)",
    "app.services.medication_schedule.medication_is_as_needed": "host medication reminders for existing doctor-entered labels (patient_medications.py, patient_settings.py, plan_save.py, reminder jobs)",
    "app.services.medication_schedule.medication_slots_on": "host medication reminders for existing doctor-entered labels (patient_medications.py, patient_settings.py, plan_save.py, reminder jobs)",
    "app.services.medication_schedule.medication_schedule_requires_configuration": "host medication reminders for existing doctor-entered labels (patient_medications.py, patient_settings.py, plan_save.py, reminder jobs)",
    "app.services.medication_schedule.medication_course_requires_configuration": "host medication reminders for existing doctor-entered labels (patient_medications.py, patient_settings.py, plan_save.py, reminder jobs)",
    "app.services.medication_schedule.configure_medication_schedule": "host medication reminders for existing doctor-entered labels (patient_medications.py, patient_settings.py, plan_save.py, reminder jobs)",
    "app.services.medication_schedule.activate_medication_course": "host medication reminders for existing doctor-entered labels (patient_medications.py, patient_settings.py, plan_save.py, reminder jobs)",
    "app.services.medication_schedule.medication_active_on": "host medication reminders for existing doctor-entered labels (patient_medications.py, patient_settings.py, plan_save.py, reminder jobs)",
}


def test_the_engine_never_imports_host_only_code():
    """Host-only code is restored for the assembled backend; the generation engine never reaches it."""
    offenders = []
    for path in sorted((ROOT / "app" / "features" / "plan_generation").rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and node.module:
                names = {f"{node.module}.{a.name}" for a in node.names} | {node.module}
            elif isinstance(node, ast.Import):
                names = {a.name for a in node.names}
            else:
                continue
            hit = names & set(HOST_ONLY)
            if hit:
                offenders.append(f"{path.relative_to(ROOT).as_posix()}:{node.lineno} {sorted(hit)}")
    assert offenders == [], "the engine imports host-only code:\n" + "\n".join(offenders)

