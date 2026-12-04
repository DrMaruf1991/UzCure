from app.services.rehab.outcome_prediction import OutcomePredictionEngine


def test_unlinked_patient_payload_cannot_produce_outcome_prediction():
    engine = OutcomePredictionEngine()

    result = engine.predict_all(
        body_system="NEURO_BRAIN",
        patient_data={"age": 70, "pain_level": 8},
    )

    assert result["status"] == "clinician_input_required"
    assert result["predicted"] is False
    assert "complete patient record" in result["reason"]


def test_all_public_prediction_components_fail_closed():
    engine = OutcomePredictionEngine()
    results = [
        engine.predict_fim_gain({}),
        engine.predict_discharge({}),
        engine.predict_fall_risk({}),
        engine.predict_readmission({}),
        engine.predict_condition_specific("CARDIAC", {}),
        engine.predict_return_to_work({}),
    ]

    assert all(result["predicted"] is False for result in results)
