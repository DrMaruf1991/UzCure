"""A doctor's specialty reaches clients as a specialty or null — never as a placeholder.

`Doctor.specialty` defaults to the stored placeholder "unspecified"
(app/models/doctor.py). canonicalize_specialty() already treats "unspecified",
"general", "unknown" and "" as "no specialty", yet most serializers passed the raw
column through and admin.py manufactured "unspecified" when no profile existed.
Measured on the local stack and staging: GET /patients/me/doctors answered
`"specialty": "unspecified"` and Patient Settings printed the word under the
doctor's name in all four languages.

Three barriers: the helper itself, the real /patients/me/doctors handler, and a
source guard that fails when any API module serializes a doctor's specialty
without public_specialty(), so a new endpoint cannot reintroduce the leak.
"""

import ast
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

API_DIR = Path(__file__).resolve().parents[2] / "app" / "api"


@pytest.mark.parametrize(
    "value", [None, "", "  ", "unspecified", "Unspecified", "general", "unknown", " UNKNOWN "]
)
def test_placeholders_are_no_specialty(value):
    from app.services.doctor_specialty import public_specialty

    assert public_specialty(value) is None


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("rehabilitation", "rehabilitation"),
        (" neurology ", "neurology"),
        ("sports_medicine", "sports_medicine"),
    ],
)
def test_real_values_pass_through_including_unrecognised_keys(value, expected):
    from app.services.doctor_specialty import public_specialty

    # An unrecognised key is still information; the web client de-snakes it.
    assert public_specialty(value) == expected


def test_patients_me_doctors_returns_null_for_the_default_placeholder(monkeypatch):
    from app.api.endpoints import patients

    monkeypatch.setattr(patients, "active_assignment_filter", lambda **kwargs: True)
    assignment = SimpleNamespace(role="primary", assigned_at=None, created_at=None)
    doctor_user = SimpleNamespace(id=11, full_name="O-INT Test Doctor")
    doctor_profile = SimpleNamespace(specialty="unspecified", is_verified=True)

    db = MagicMock()
    patient_query, doctors_query = MagicMock(), MagicMock()
    patient_query.filter.return_value.first.return_value = SimpleNamespace(id=7)
    doctors_query.join.return_value.outerjoin.return_value.filter.return_value.order_by.return_value.all.return_value = [
        (assignment, doctor_user, doctor_profile)
    ]
    db.query.side_effect = [patient_query, doctors_query]

    response = patients.get_my_assigned_doctors(
        token_data=SimpleNamespace(role="patient", id=4), db=db, clinic_id=1
    )
    assert [d.specialty for d in response.doctors] == [None]


# Specialty-named values in app/api that are NOT a doctor's stored specialty, each with the
# reason it is exempt. Anything else serialized under `specialty` / `doctor_specialty`
# must pass through public_specialty(). An exemption is keyed by file and exact expression,
# so a changed expression is re-examined rather than silently inherited.
NOT_A_DOCTOR_SPECIALTY = {
    ("admin_registry.py", "cached.specialty"): "exercise-registry item category",
    ("admin_vector_search.py", "request.specialty"): "search query filter echoed back",
    ("certifications.py", "data.specialty"): "certification record field typed by the doctor",
    ("clinic_admin.py", "pending.requested_specialty"): "requested canonical value under review",
    ("eb_feed.py", "pending.requested_specialty"): "requested canonical value under review",
    ("eb_feed.py", "specialty"): "validated canonical key the doctor just declared",
    ("doctor_education.py", "_field(question, 'specialty', None)"): "exam question category",
    ("doctor_education_extra.py", "case.specialty"): "clinical case category",
    ("scheduler.py", "case.specialty or 'general'"): "generated case category",
    ("scheduler.py", "specialty"): "cron job query parameter",
    ("evidence_registry_api.py", "specialty"): "evidence registry path parameter",
    ("registry_video_review.py", "specialty"): "exercise registry specialty filter, not Doctor.specialty",
    ("mdt.py", "'Lead Physician'"): "MDT member role label, not Doctor.specialty",
    ("mdt.py", "specialty"): "MDT member specialty typed by the team, not Doctor.specialty",
    ("mdt_coordination.py", "'Lead Physician'"): "MDT participant role label, not Doctor.specialty",
    ("__init__.py", "await run_in_threadpool(stored_specialty)"): (
        "input to specialty_required() in the specialty hold, never serialized"
    ),
}

SPECIALTY_NAMES = {"specialty", "doctor_specialty"}


def _specialty_values(tree):
    """Every value serialized under a specialty name: call keywords and dict-literal keys."""
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            for keyword in node.keywords:
                if keyword.arg in SPECIALTY_NAMES:
                    yield node, keyword.arg, keyword.value
        elif isinstance(node, ast.Dict):
            for key, value in zip(node.keys, node.values):
                if isinstance(key, ast.Constant) and key.value in SPECIALTY_NAMES:
                    yield node, key.value, value


def test_no_api_module_serializes_a_doctor_specialty_without_public_specialty():
    offenders = []
    for path in sorted(API_DIR.rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for _, name, value in _specialty_values(tree):
            source = ast.unparse(value)
            if "public_specialty(" in source or source == "None":
                continue
            if (path.name, source) in NOT_A_DOCTOR_SPECIALTY:
                continue
            offenders.append(f"{path.name}:{value.lineno} {name}={source}")
    assert offenders == [], "doctor specialty serialized without public_specialty():\n" + "\n".join(
        offenders
    )


def test_every_model_that_receives_public_specialty_accepts_null():
    """public_specialty() returns None for a placeholder; a `str` field turns that into a 500."""
    import importlib

    from pydantic import BaseModel, ValidationError

    offenders = []
    for path in sorted(API_DIR.rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        dotted = ".".join(path.relative_to(API_DIR.parent.parent).with_suffix("").parts)
        for call, name, value in _specialty_values(tree):
            if not isinstance(call, ast.Call) or not isinstance(call.func, ast.Name):
                continue
            if "public_specialty(" not in ast.unparse(value):
                continue
            model = getattr(importlib.import_module(dotted), call.func.id, None)
            if not (isinstance(model, type) and issubclass(model, BaseModel)):
                continue
            try:
                model.__pydantic_validator__.validate_assignment(
                    model.model_construct(), name, None
                )
            except ValidationError:
                offenders.append(f"{path.name}:{value.lineno} {call.func.id}.{name}")
    assert offenders == [], "a model rejects the null public_specialty() returns:\n" + "\n".join(
        offenders
    )


def test_admin_user_detail_reports_the_placeholder_as_null():
    from app.api.endpoints import admin

    user = SimpleNamespace(
        id=1,
        role="doctor",
        full_name="O-INT Doctor",
        phone="+998900000000",
        is_active=True,
        phone_verified=True,
        created_at=None,
        updated_at=None,
    )
    doctor = SimpleNamespace(
        id=3, specialty="unspecified", is_verified=True, verified_at=None, is_public_profile=False
    )
    db = MagicMock()
    user_query, doctor_query = MagicMock(), MagicMock()
    user_query.filter.return_value.first.return_value = user
    doctor_query.filter.return_value.first.return_value = doctor
    db.query.side_effect = [user_query, doctor_query]

    response = admin.get_admin_user_detail(user_id=1, _=SimpleNamespace(id=9), db=db)
    assert response.doctor_profile["specialty"] is None


def test_the_doctors_own_profile_reports_the_placeholder_as_null_with_its_status():
    from app.api.endpoints import doctor_profiles

    source = ast.parse((API_DIR / "endpoints" / "doctor_profiles.py").read_text(encoding="utf-8"))
    own_profile = next(
        node
        for node in ast.walk(source)
        if isinstance(node, ast.FunctionDef)
        and node.name == doctor_profiles.get_my_doctor_profile.__name__
    )
    keys = {
        key.value: ast.unparse(value)
        for node in ast.walk(own_profile)
        if isinstance(node, ast.Dict)
        for key, value in zip(node.keys, node.values)
        if isinstance(key, ast.Constant)
    }
    # null specialty, with the status the "confirm your specialty" state keys on.
    assert keys["specialty"] == "public_specialty(doctor.specialty)"
    assert keys["specialty_status"] == "doctor.specialty_status"
