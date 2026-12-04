from app.api.endpoints.teleconsult import TeleconsultSessionResponse


def test_patient_sessions_response_hides_legacy_transport_fields() -> None:
    fields = TeleconsultSessionResponse.model_fields

    assert "room_url" not in fields
    assert "platform" not in fields
    assert "time_until" not in fields
    assert "seconds_until" not in fields

