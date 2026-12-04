"""S9: no web API surface answers a clinical question from a hardcoded table, keyword list or threshold.

Staging 2026-10-11 (staging-probes/S9b/before.txt, API 61743d5): /api/exercises/registry/* (the
specialty-partitioned registry and the post-sternotomy week template), /api/dpi (a fixed-weight
deterioration risk score), /api/pose and /api/v1/exercise-monitoring (joint-angle and pain limits
per exercise), /api/v1/trajectory (expected recovery curves per condition) and /api/mpib (a
red-team test harness) were mounted and answering. None has a web caller or a mobile mount.

Invariant: every method under each prefix answers 410 to a signed-in caller, the modules that held
the tables are gone, and the patient's task carries the plan's exercise name, not a keyword rewrite.
"""

from __future__ import annotations

import importlib.util
import inspect
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from app.api.deps import get_current_user
from app.main import app

RETIRED = [
    ("GET", "/api/exercises/registry/stats"),
    ("GET", "/api/exercises/registry/neuro?limit=1"),
    ("GET", "/api/exercises/registry/cardiac/post-sternotomy?weeks_post_op=3"),
    ("GET", "/api/exercises/registry/search?query=squat"),
    ("GET", "/api/dpi/stats"),
    ("POST", "/api/dpi/assess"),
    ("GET", "/api/pose/exercises/supported"),
    ("POST", "/api/pose/sessions/start"),
    ("GET", "/api/v1/exercise-monitoring/monitorable"),
    ("POST", "/api/v1/exercise-monitoring/session-result"),
    ("GET", "/api/v1/trajectory/1"),
    ("GET", "/api/mpib/attacks"),
    ("POST", "/api/mpib/run"),
]

GONE_MODULES = [
    "app.api.endpoints.dpi",
    "app.api.endpoints.pose_detection",
    "app.api.endpoints.exercise_monitoring_api",
    "app.api.endpoints.trajectory_api",
    "app.api.endpoints.mpib_api",
    "app.services.rehab.exercise_monitoring",
    "app.services.rehab.outcome_trajectory_analyzer",
    "app.services.rehab.mpib_test_harness",
    "app.services.rehab.vision_guard",
    "app.services.patient_safety_prefilter",
    "app.seeds.seed_exercise_tags",
    "app.seeds.seed_mesh_mappings",
    "app.seeds.seed_form_rules",
]


@pytest.fixture
def client():
    app.dependency_overrides[get_current_user] = lambda: SimpleNamespace(id=1, role="doctor", is_active=True)
    try:
        yield TestClient(app, raise_server_exceptions=False)
    finally:
        app.dependency_overrides.pop(get_current_user, None)


@pytest.mark.parametrize("method,path", RETIRED)
def test_the_surface_is_retired(client, method, path):
    response = client.request(method, path, json={})
    assert response.status_code == 410, (method, path, response.status_code, response.text[:200])


@pytest.mark.parametrize("module", GONE_MODULES)
def test_the_rule_table_is_gone(module):
    assert importlib.util.find_spec(module) is None, module


def test_the_patient_task_carries_the_plans_exercise_name():
    from app.api.endpoints import today_tasks

    assert not hasattr(today_tasks, "simplify_exercise_name")
    assert not hasattr(today_tasks, "_SIMPLIFICATIONS")
    source = inspect.getsource(today_tasks)
    assert "name=exercise.exercise_name," in source
    assert "app.services.registries" not in source


def test_the_service_seeds_no_clinical_table():
    from app.seeds import run_all

    source = inspect.getsource(run_all.run_v61_seeds)
    assert "_seeds_to_run: list = []" in source


def test_a_manual_exercise_without_a_dose_is_refused():
    """S9: no 3 x 10 "daily" default dose; the doctor states it or the request is refused."""
    from pydantic import ValidationError

    from app.api.endpoints.plan_exercises import ExerciseCreate

    with pytest.raises(ValidationError):
        ExerciseCreate(exercise_name="Wall squat")
    assert ExerciseCreate(exercise_name="Wall squat", sets=2, reps=8, frequency="daily").sets == 2
