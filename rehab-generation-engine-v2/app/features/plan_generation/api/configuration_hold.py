"""Expose an operator configuration hold without inventing clinical progress."""


def queued_configuration_hold(status: str) -> str | None:
    if status != "queued":
        return None
    from app.features.plan_generation.infrastructure.configured_policy import generation_policy_condition

    if not generation_policy_condition()["ok"]:
        return "clinical_policy_approval_required"
    return None
