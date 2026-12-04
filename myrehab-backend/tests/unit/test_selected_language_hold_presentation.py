"""A held assessment stops safely without buying a translation call."""

import pytest
import asyncio
import json

from app.features.plan_generation.application.candidate_runner import (
    clinical_context_assessment,
    c4_hold,
)
from app.features.plan_generation.application.clinical_hold_presentation import (
    public_clinical_assessment,
)
from tests.bench import candidate_hooks
from tests.bench.schema_double import SchemaDrivenProvider
from tests.unit.test_candidate_three_stage_pipeline import _pipeline


@pytest.mark.parametrize(
    "language,text",
    [
        ("en", "Current anticoagulant dose is not stated; do not assume clearance."),
        ("ru", "Текущая доза антикоагулянта не указана; не предполагайте наличие разрешения."),
        ("uz", "Antikoagulyantning joriy dozasi ko‘rsatilmagan; ruxsat berilgan deb hisoblamang."),
        (
            "uz-cyrl",
            "Антикоагулянтнинг жорий дозаси кўрсатилмаган; рухсат берилган деб ҳисобламанг.",
        ),
    ],
)
def test_generated_hold_prose_survives_without_english_server_wrappers_or_extra_call(
    language, text
):
    def assess(req, value):
        assert json.loads(req.user_message)["target_language"] == language
        result = candidate_hooks.assess(req, value)
        result["proposed_disposition"] = "HOLD"
        result["disposition_reason"] = text
        return result

    provider = SchemaDrivenProvider(
        hooks={**candidate_hooks.HOOKS, "assess_patient_context": assess}
    )
    outcome = asyncio.run(
        _pipeline(provider).run(
            case_text="Clinically stable adult after knee surgery.",
            target_language=language,
            source_ids=["src-1", "src-2"],
        )
    )
    # The plan is generated in the selected language and the model's reason
    # travels on it verbatim: no English wrapper, no translation call.
    assert outcome.disposition == "PROCEED"
    stages = [call.stage for call in provider.calls]
    assert not any("translat" in stage for stage in stages), stages
    assert outcome.artifact["target_language"] == language
    review = outcome.artifact["safety_review"]
    assert review["state"] == "DOCTOR_ATTENTION"
    assert review["reason"] == text
