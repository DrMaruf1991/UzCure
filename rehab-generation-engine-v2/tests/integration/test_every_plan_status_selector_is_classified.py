"""R2 guard: no status-based RehabPlan selector can bypass the current-plan authority unseen.

The R2 root was a class, not one line: selectors chose "the patient's plan" by status
with their own predicate, and nine of them had no current-version half, so a plan a
delivered revision had replaced was re-scheduled, listed and executed. The fix routes
every patient-facing selector through app.services.current_plan (`current_plans`,
`current_plan_clause`, `current_executable_plan`, `is_current_executable`).

This file reads every module under app/ the way Python will (ast) and finds every
predicate on RehabPlan.status: `RehabPlan.status == / != / in`, `.in_()`, `.is_()`,
`func.lower(RehabPlan.status)...`, and raw SQL text naming rehab_plans and a status
comparison. Each (file, function) holding one must be listed in CLASSIFIED with the
reason it is not "the plan the patient performs" (doctor and admin counts, history
reads, lifecycle writers). A new selector fails here until it is routed through the
authority or classified by a reviewer. ROUTED pins the selectors this fix moved onto
the authority, so none of them can drift back to a private predicate.

Runs where the host modules exist: the tree host-integration/assemble.sh builds.
"""
from __future__ import annotations

import ast
import re
from pathlib import Path

import pytest

pytest.importorskip("app.api.endpoints.tasks", reason="host modules absent: run in the assembled tree")

ROOT = Path(__file__).resolve().parents[2]
AUTHORITY = "app/services/current_plan.py"
AUTHORITY_NAMES = {"current_plans", "current_plan_clause", "current_executable_plan", "is_current_executable"}
_SQL = re.compile(r"rehab_plans\b.*?\bstatus\s*(=|<>|!=|\bIN\b)", re.S | re.I)

# (file, function) -> why this status predicate is not a selection of the plan the patient performs.
CLASSIFIED = {
    ("app/api/endpoints/admin.py", "_build_admin_doctor_detail"): "admin counts of a doctor's plans per status",
    ("app/api/endpoints/clinic_admin.py", "_build_patient_response"): "clinic-admin roster flag (any plan in progress, drafts included)",
    ("app/api/endpoints/clinic_admin.py", "_build_patient_responses_bulk"): "clinic-admin roster flag, bulk form of the above",
    ("app/api/endpoints/clinic_admin.py", "list_clinic_patients"): "clinic-admin roster filter",
    ("app/api/endpoints/clinic_admin.py", "list_clinic_doctors"): "clinic-admin count of a doctor's plans",
    ("app/api/endpoints/clinic_admin.py", "get_clinic_doctor_detail"): "clinic-admin count of a doctor's plans",
    ("app/api/endpoints/clinic_admin.py", "get_clinic_stats"): "clinic statistics counts",
    ("app/api/endpoints/doctor/dashboard.py", "get_doctor_dashboard_summary"): "doctor dashboard counts, already current-version scoped",
    ("app/api/endpoints/doctor_analytics.py", "get_doctor_analytics_summary"): "doctor analytics counts, already current-version scoped",
    ("app/api/endpoints/doctor_analytics.py", "get_doctor_compliance_overview"): "doctor analytics, already current-version scoped",
    ("app/api/endpoints/doctor_workload.py", "_compute_risk_score"): "doctor workload score count",
    ("app/api/endpoints/fhir.py", "search_fhir_careplans"): "FHIR export filtered by the caller's status parameter (history included by design)",
    ("app/api/endpoints/plan_approval.py", "get_pending_plans"): "doctor review queue (draft/validated), never executable",
    ("app/api/endpoints/plans.py", "_get_patient_plan_detail"): "patient READ over patient_readable_plans, serving replaced versions as history with is_current_version/superseded_by_plan_id; actions go through require_actionable_plan",
    ("app/api/endpoints/territory.py", "get_territory_care_plans"): "community-care queue, already current-version scoped",
    ("app/api/endpoints/territory.py", "get_territory_care_plan"): "community-care read of a plan opened from that queue",
    # a265056 extracted the authorization half of read_content into _authorized_content
    # (predicate unchanged, media_routes.py:298); both GET/HEAD and native streaming use it.
    ("app/features/plan_generation/api/media_routes.py", "_authorized_content"): "published demonstration media of any delivered plan, history included",
    ("app/features/plan_generation/infrastructure/source_permission_repo.py", "SourcePermissionRepository._bind_media_recipient"): "current permission read principal for the exact published demonstration, matching media_routes._authorized_content; delivered history included, never selects executable tasks",
    ("app/db/source_permission_rls.py", "<module>"): "read-only permission RLS for that exact published demonstration and current recipient relationship; delivered history included, no INSERT or task execution authority",
    ("app/features/plan_generation/infrastructure/plan_writer.py", "SqlPlanWriter._mark_delivered_sync"): "the delivery writer itself (approved -> delivered; supersession sets the replaced plan to expired)",
    ("app/scripts/backfill_approved_to_delivered.py", "run"): "one-off operator backfill",
    ("app/services/analytics_service.py", "get_doctor_dashboard_stats"): "doctor dashboard counts",
    ("app/services/analytics_service.py", "get_population_health_stats"): "population counts",
    ("app/services/background_scheduler.py", "weekly_analytics_job"): "weekly analytics count",
    ("app/services/doctor_today.py", "_plan_review_sources"): "doctor review queue (pending statuses), already current-version scoped",
    ("app/services/patient_plan_access.py", "_readable_status_clause"): "the patient READ projection (history included); not an execution selector",
    ("app/services/plan_activation.py", "activate_due_plans"): "lifecycle writer delivered -> active, already current-version scoped",
    ("app/services/plan_limit_service.py", "count_active_plans_for_patient"): "plan-slot count for the generation limit (current and waiting approved)",
    ("app/api/endpoints/today_tasks.py", "submit_today_feedback"): "authorizes the patient's own daily-log write (patient and date, no plan content read); a red-flag report sent with a replaced plan's id must still be recorded, never refused",
}

# Selectors this fix routed through the authority (R2). Each must keep calling it.
ROUTED = {
    ("app/services/task_service.py", "generate_tasks_for_patient_date"),
    ("app/services/task_service.py", "_require_task_execution_allowed"),
    # The one selector of the Today READS (get_today_tasks, get_today_status).
    ("app/api/endpoints/today_tasks.py", "_current_patient_plan"),
    ("app/api/endpoints/checkin.py", "get_patient_baseline_pain"),
    ("app/api/endpoints/patient_upcoming.py", "get_exercises_for_period"),
    ("app/api/endpoints/exercises.py", "get_my_exercises"),
    ("app/api/endpoints/patient_progress.py", "get_my_progress"),
    ("app/api/endpoints/rehab_sessions.py", "_startable_plan"),
    ("app/api/endpoints/patient_home.py", "get_patient_home"),
    ("app/api/endpoints/patient_exercises.py", "get_patient_exercises"),
    ("app/api/endpoints/patient_plan_detail.py", "get_patient_plan_detail"),
    ("app/api/endpoints/patient_progress_tracking.py", "get_patient_progress"),
    ("app/api/endpoints/patient_education.py", "get_patient_context_plan"),
    ("app/services/task_scheduler.py", "TaskSchedulerService.generate_tasks_for_date"),
    ("app/services/safety_monitor.py", "patient_plan_pain_threshold"),
    ("app/services/plan_slicer.py", "PlanSlicer._get_active_plan_and_rules"),
    ("app/services/treatment_burden.py", "_active_plan"),
    ("app/services/notification_jobs.py", "adherence_nudge_job"),
    ("app/services/notification_jobs.py", "documentation_check_job"),
    ("app/services/notification_jobs.py", "_active_current_plans"),
    ("app/services/missing_vitals_detector.py", "missing_vitals_detector_job"),
    ("app/services/analytics_service.py", "get_patient_progress_summary"),
}


def _is_status(node) -> bool:
    if isinstance(node, ast.Attribute) and node.attr == "status":
        return isinstance(node.value, ast.Name) and node.value.id == "RehabPlan"
    # func.lower(RehabPlan.status)
    return isinstance(node, ast.Call) and bool(node.args) and _is_status(node.args[0])


def _hit(node) -> bool:
    if isinstance(node, ast.Compare):
        return _is_status(node.left) or any(_is_status(c) for c in node.comparators)
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
        return node.func.attr in {"in_", "not_in", "notin_", "is_", "isnot", "is_not"} and _is_status(node.func.value)
    return isinstance(node, ast.Constant) and isinstance(node.value, str) and bool(_SQL.search(node.value))


def _scan(path: Path):
    """(top-level function or Class.method, set of names it references, status-predicate lines)."""
    tree = ast.parse(path.read_text(encoding="utf-8"))
    found: dict[str, dict] = {}

    def visit(node, scope: str):
        for child in ast.iter_child_nodes(node):
            inner = scope
            if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                # Nested functions belong to their outermost function (or Class.method).
                if not scope or (scope.count(".") == 0 and isinstance(node, ast.ClassDef)):
                    inner = f"{scope}.{child.name}" if scope else child.name
            entry = found.setdefault(inner or "<module>", {"names": set(), "lines": []})
            if isinstance(child, ast.Name):
                entry["names"].add(child.id)
            elif isinstance(child, ast.Attribute):
                entry["names"].add(child.attr)
            if _hit(child):
                entry["lines"].append(child.lineno)
            visit(child, inner)

    visit(tree, "")
    return found


@pytest.fixture(scope="module")
def tree():
    out = {}
    for path in sorted((ROOT / "app").rglob("*.py")):
        rel = path.relative_to(ROOT).as_posix()
        for scope, entry in _scan(path).items():
            out[(rel, scope)] = entry
    return out


def test_every_status_predicate_is_routed_or_classified(tree):
    unclassified = sorted(
        f"{rel}::{scope} (lines {entry['lines']})"
        for (rel, scope), entry in tree.items()
        if entry["lines"] and rel != AUTHORITY and (rel, scope) not in CLASSIFIED
    )
    assert not unclassified, (
        "a status-based RehabPlan selector bypasses app.services.current_plan. Route it through "
        "current_plans/current_plan_clause, or add it to CLASSIFIED with the reason it is not the "
        "plan the patient performs:\n" + "\n".join(unclassified)
    )


def test_every_classification_still_names_a_real_predicate(tree):
    stale = sorted(f"{rel}::{scope}" for (rel, scope) in CLASSIFIED if not tree.get((rel, scope), {}).get("lines"))
    assert not stale, "CLASSIFIED names selectors that no longer hold a status predicate: " + ", ".join(stale)


def test_every_routed_selector_reads_through_the_authority(tree):
    drifted = sorted(
        f"{rel}::{scope}"
        for rel, scope in ROUTED
        if not (tree.get((rel, scope), {}).get("names", set()) & AUTHORITY_NAMES)
        or tree.get((rel, scope), {}).get("lines")
    )
    assert not drifted, "R2 selectors no longer read through app.services.current_plan: " + ", ".join(drifted)


def test_the_guard_sees_the_predicate_shapes_it_claims(tmp_path):
    """The scanner itself: each shape the R2 selectors used is found."""
    sample = tmp_path / "sample.py"
    sample.write_text(
        "def a(db):\n    return db.query(RehabPlan).filter(RehabPlan.status == 'active')\n"
        "def b(db):\n    return db.query(RehabPlan).filter(RehabPlan.status.in_(['active']))\n"
        "def c(db):\n    return db.query(RehabPlan).filter(func.lower(RehabPlan.status).in_(S))\n"
        "def d(db):\n    return text(\"SELECT 1 FROM rehab_plans WHERE status = 'active'\")\n"
        "def e(db):\n    return current_plans(db, patient_id=1)\n",
        encoding="utf-8",
    )
    found = _scan(sample)
    assert [bool(found[f]["lines"]) for f in "abcde"] == [True, True, True, True, False]


async def test_retired_contextual_job_has_no_selector_or_clinical_delivery():
    from app.services.notification_contextual import smart_contextual_notification_job
    path = ROOT / "app/services/notification_contextual.py"
    body = ast.parse(path.read_text(encoding="utf-8"))
    job = next(n for n in body.body if isinstance(n, ast.AsyncFunctionDef) and n.name == "smart_contextual_notification_job")
    calls = [n for n in ast.walk(job) if isinstance(n, ast.Call)]
    assert len(calls) == 1 and isinstance(calls[0].func, ast.Attribute)
    assert isinstance(calls[0].func.value, ast.Name) and calls[0].func.value.id == "logger"
    assert await smart_contextual_notification_job() == {"sent": 0, "reason": "patient_evidence_review_required"}
