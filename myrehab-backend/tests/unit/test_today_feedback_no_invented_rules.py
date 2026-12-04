from app.api.endpoints.today_tasks import PatientFeedback, _reported_event_codes


def test_pain_score_is_recorded_without_inventing_a_red_flag_threshold():
    feedback = PatientFeedback(pain_score=10)

    assert _reported_event_codes(feedback) == []


def test_explicit_patient_events_are_preserved_for_clinician_review():
    feedback = PatientFeedback(
        chest_discomfort=True,
        fell_or_nearly_fell=True,
        shortness_of_breath=True,
        dizziness=True,
    )

    assert _reported_event_codes(feedback) == [
        "CHEST_DISCOMFORT",
        "FALL_EVENT",
        "SHORTNESS_OF_BREATH",
        "DIZZINESS",
    ]


def test_a_single_report_is_never_dropped_for_lacking_a_companion_symptom():
    """S9 (P6): shortness of breath or dizziness alone reached nobody; only the pair, as an
    inferred CARDIOPULMONARY_SYMPTOMS, did. Each explicit report is passed on as itself."""
    assert _reported_event_codes(PatientFeedback(shortness_of_breath=True)) == ["SHORTNESS_OF_BREATH"]
    assert _reported_event_codes(PatientFeedback(dizziness=True)) == ["DIZZINESS"]
