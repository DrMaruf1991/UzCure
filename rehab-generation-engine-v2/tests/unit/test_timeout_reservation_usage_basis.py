from app.features.plan_generation.application.durable_usage import reconcile_durable_usage

def test_durable_timeout_reservation_keeps_its_measurement_basis():
    values=reconcile_durable_usage([dict(id=1,attempt_no=1,stage="author_grounded_rehabilitation_plan",
        outcome="timeout",input_tokens=1000,output_tokens=500,estimated_cost_usd=0.7,
        usage_basis="reserved_estimate")],current={},attempt_no=2)
    assert values["estimated_usage_calls"] == 1
    assert values["by_stage"]["author_grounded_rehabilitation_plan"]["usage_is_estimated"] is True


def test_lightweight_status_projection_cannot_erase_known_estimated_basis():
    from app.features.plan_generation.application.durable_usage import stage_usage_for_read
    rows=[dict(id=1,attempt_no=1,stage="author",outcome="timeout",input_tokens=1000,
               output_tokens=500,estimated_cost_usd=0.7)]
    prior=reconcile_durable_usage([{**rows[0],"usage_basis":"reserved_estimate"}],current={},attempt_no=1)["by_stage"]
    stages=stage_usage_for_read(rows,attempt_no=2,prior_stages=prior)
    assert stages["author"]["usage_is_estimated"] is True
    assert stages["author"]["estimated_usage_calls"] == 1
