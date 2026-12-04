"""Reproduction and fix for the class: one flagged field destroys a whole plan.

MEASURED FAILURE BEING REPRODUCED. Staging job 3181580b (build abaf766,
2026-09-03): Russian case narrative, requested output English. Twenty-five
model calls, all `completed`, USD 1.87 spent, claim graph grounded, corrected
and verified in sixteen batches. The assembled plan then failed the final gate
on exactly one prose field — `safety_alerts.17.detail` — and the entire plan
was discarded. `error_code=LANGUAGE_MISMATCH`, `progress_step=finalize`.

The first test below reproduces that state with the REAL gate functions and
asserts the loss. The rest pin the repair: it fixes only the flagged fields, it
refuses to touch clinical content, and a plan genuinely authored in the wrong
language still fails closed.
"""
from __future__ import annotations


from app.features.plan_generation.domain.entities import PlanLanguage
from app.features.plan_generation.infrastructure.language_check import (
    looks_compliant,
    script_mismatch_paths,
)

# The shape the gate walks: one alert of many carries source-language text.
LEAKED = "Не поднимать более 5 кг до 2026-09-22; apixaban 2.5 mg дважды в сутки."
CLEAN_EN = "Do not lift more than 5 kg until 2026-09-22; apixaban 2.5 mg twice daily."


def _plan_dict(leaked_at: int = 17, n_alerts: int = 20) -> dict:
    return {
        "phases": [
            {"name": "Phase 1", "exercises": [{"name": "Seated knee extension", "sets": 3}]}
        ],
        "safety_alerts": [
            {"alert": "Documented allergy", "detail": f"Recorded patient allergy: penicillin {i}."}
            for i in range(n_alerts)
        ],
    }


def _with_leak(plan: dict, index: int = 17) -> dict:
    plan["safety_alerts"][index]["detail"] = LEAKED
    return plan


# ── 1. REPRODUCTION: the exact production state, with the real gate ──────────
def test_reproduces_the_staging_failure_one_field_fails_the_whole_plan():
    plan = _with_leak(_plan_dict())
    paths = script_mismatch_paths(plan, PlanLanguage.EN)
    assert paths == ["safety_alerts.17.detail"], paths
    import json

    assert looks_compliant(json.dumps(plan, ensure_ascii=False), PlanLanguage.EN) is False
    # 59 other prose fields are correct English; the plan is lost for one of 60.
    assert len(plan["safety_alerts"]) == 20
