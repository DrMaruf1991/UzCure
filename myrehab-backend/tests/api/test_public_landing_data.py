from app.api.endpoints import public_landing_data
from app.main import app


def test_public_landing_data_uses_runtime_registry_and_server_catalog(monkeypatch):
    monkeypatch.setattr(
        public_landing_data,
        "get_stats",
        lambda: {"total": 2461, "videos_verified": 1014},
    )

    payload = public_landing_data.build_landing_data()

    assert payload.performance.api_status == "operational"
    assert payload.performance.exercise_catalog_count == 2461
    assert payload.performance.verified_video_count == 1014
    # Four, not three (audit L-14). Every one of the 2,461 registry exercises
    # carries four authored names (9844/9844 verified against production), and a
    # generation is released only when all four languages pass.
    assert payload.performance.supported_languages == 4
    assert payload.performance.governed_roles == 7
    assert [(plan.id, plan.monthly_price_minor) for plan in payload.subscription_plans] == [
        ("free", 0),
        ("starter", 1300),
        ("pro", 2000),
        ("family", 3000),
        ("enterprise", None),
    ]
    assert next(plan for plan in payload.subscription_plans if plan.id == "pro").popular is True
    assert (
        next(plan for plan in payload.subscription_plans if plan.id == "enterprise").custom_quote
        is True
    )


def test_public_landing_data_contains_no_sensitive_or_clinical_fields(monkeypatch):
    monkeypatch.setattr(public_landing_data, "get_stats", lambda: {"total": 0})

    serialized = public_landing_data.build_landing_data().model_dump_json().lower()

    for forbidden in (
        "patient_id",
        "clinic_id",
        "database",
        "commit",
        "token",
        "secret",
        "password",
        "hostname",
    ):
        assert forbidden not in serialized


def test_public_landing_data_route_is_registered_without_authentication_dependency():
    operation = app.openapi()["paths"]["/api/public/landing-data"]["get"]

    assert operation["responses"]["200"]
    assert "security" not in operation
