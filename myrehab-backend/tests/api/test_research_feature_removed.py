"""The retired preference feature has no active route or safety-screen control."""
from pathlib import Path


def test_real_app_registers_no_ai_or_research_preference_routes():
    from app.main import app
    forbidden = ("/api/consent/", "/api/research-consent/")
    assert not [path for path in app.openapi()["paths"] if path.startswith(forbidden)]


def test_about_safety_does_not_publish_research_choices():
    from app.api.endpoints.about_safety import AboutSafetyResponse
    assert "research" not in AboutSafetyResponse.model_fields


def test_no_active_preference_models_or_endpoints():
    import app
    root = Path(app.__file__).parent
    for relative in ("models/ai_consent.py", "models/research_consent.py",
                     "api/endpoints/research_consent.py"):
        assert not (root / relative).exists(), relative
