"""Response-model fidelity — a response_model must not silently DROP the fields the
handler actually returns.

Several patient endpoints declared a response_model whose fields did not overlap the
dict the handler returns, so FastAPI serialized the response to nulls/stripped fields
(the real payload never reached the client). These tests lock the corrected models:
constructing each with the handler's real shape must preserve the meaningful fields.
"""


def test_chart_data_response_preserves_metric_and_data():
    # GET /api/outcomes/my/chart-data returns {metric, unit, data:[...]}.
    from app.schemas.responses import ChartDataResponse

    m = ChartDataResponse(
        metric="pain", unit="score", data=[{"date": "2026-07-01", "value": 3, "max": 10}]
    )
    d = m.model_dump()
    assert d.get("metric") == "pain"
    assert d.get("unit") == "score"
    assert isinstance(d.get("data"), list) and d["data"] and d["data"][0]["value"] == 3


def test_progress_stats_response_preserves_status_and_stats():
    # GET /api/patients/stats returns {status, stats:{...}}.
    from app.schemas.responses import ProgressStatsResponse

    m = ProgressStatsResponse(status="active", stats={"current_day": 3, "adherence_rate": 88.0})
    d = m.model_dump()
    assert d.get("status") == "active"
    assert isinstance(d.get("stats"), dict) and d["stats"]["current_day"] == 3


def test_caregiver_invite_response_preserves_token_and_link():
    # POST /api/caregivers/my/caregivers returns {id, caregiver_name, invite_token,
    # invite_link, message}. The shared CaregiverActionResponse dropped the token, so
    # the patient could never see the invite link. A dedicated model must keep them.
    from app.schemas.responses import CaregiverInviteResponse

    m = CaregiverInviteResponse(
        id=5,
        caregiver_name="Jane",
        invite_token="tok123",
        invite_link="/caregiver/accept?token=tok123",
        message="Caregiver added successfully",
    )
    d = m.model_dump()
    assert d.get("id") == 5
    assert d.get("invite_token") == "tok123"
    assert d.get("invite_link") == "/caregiver/accept?token=tok123"
    assert d.get("caregiver_name") == "Jane"


def test_learning_card_response_carries_multilang_fields_for_mydisease_ui():
    # The patient "My Disease" page reads title_en/ru/uz, content_en/ru/uz,
    # theme_type, evidence_source, action_item(+_ru/_uz) and emoji_header from
    # GET /api/patient/learning/cards. Lock that contract so a schema change can't
    # silently blank the page.
    from datetime import datetime, timezone
    from app.schemas.education import PatientEducationCardResponse

    m = PatientEducationCardResponse(
        id=1,
        patient_id=2,
        theme_type="disease_news",
        title_en="Knee recovery",
        title_ru="Восстановление",
        title_uz="Tiklanish",
        content_en="Move gently.",
        content_ru="Двигайтесь мягко.",
        content_uz="Yumshoq harakat.",
        action_item="Walk 10 minutes.",
        evidence_source="WHO rehabilitation guidance",
        emoji_header="🦵",
        read_time_minutes=2,
        is_read=False,
        delivered_at=datetime(2026, 7, 16, tzinfo=timezone.utc),
    )
    d = m.model_dump()
    for k in (
        "title_en",
        "title_ru",
        "title_uz",
        "content_en",
        "content_ru",
        "content_uz",
        "theme_type",
        "evidence_source",
        "action_item",
        "emoji_header",
    ):
        assert k in d, f"My Disease UI depends on '{k}' — it must stay in the response"
    assert d["title_uz"] == "Tiklanish"
    assert d["evidence_source"] == "WHO rehabilitation guidance"


def test_patient_progress_summary_response_preserves_progress():
    # GET /api/patients (the progress summary) returns {status, progress:{...}, message};
    # the strict StatusResponse dropped `progress` entirely.
    from app.schemas.responses import PatientProgressSummaryResponse

    m = PatientProgressSummaryResponse(
        status="active", progress={"current_day": 2, "current_phase": 1}, message=None
    )
    d = m.model_dump()
    assert d.get("status") == "active"
    assert isinstance(d.get("progress"), dict) and d["progress"]["current_day"] == 2
