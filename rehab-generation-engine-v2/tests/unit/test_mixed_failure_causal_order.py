"""Execute stage ordering instead of inventing an impossible mixed-error row."""

import pytest

from app.features.plan_generation.application.candidate_recovery import CandidateRecoveryProvider
from tests.bench import candidate_hooks
from tests.bench.schema_double import SchemaDrivenProvider
from tests.unit.test_candidate_durable_recovery import MemoryCheckpoint
from tests.unit.test_candidate_three_stage_pipeline import CASE, _pipeline


@pytest.mark.asyncio
@pytest.mark.parametrize("crash_before_complete", [False, True])
async def test_verifier_never_starts_before_author_checkpoint_commit(crash_before_complete):
    hooks = dict(candidate_hooks.HOOKS)

    class Store(MemoryCheckpoint):
        async def write(self, key, value):
            if (
                crash_before_complete
                and key.startswith("llm:author_grounded_rehabilitation_plan:")
                and value.get("state") == "complete"
            ):
                raise RuntimeError("injected persistence failure before complete")
            await super().write(key, value)

    store = Store()
    vendor = SchemaDrivenProvider(hooks=hooks)
    outcome = await _pipeline(CandidateRecoveryProvider(vendor, store)).run(
        case_text=CASE, target_language="en", source_ids=["src-1", "src-2"]
    )
    stages = [call.stage for call in vendor.calls]
    author = next(
        value
        for key, value in store.entries.items()
        if key.startswith("llm:author_grounded_rehabilitation_plan:")
    )
    reasons = [str(getattr(finding, "code", None) or finding) for finding in outcome.findings]
    if crash_before_complete:
        assert stages == ["assess_patient_context", "author_grounded_rehabilitation_plan"]
        assert author["state"] == "pending"
        assert not any("UNKNOWN_ID_REFERENCED" in reason.upper() for reason in reasons), reasons
    else:
        assert author["state"] == "complete"
        assert "verify_complete_artifact" in stages
        assert not any("UNKNOWN_ID_REFERENCED" in reason.upper() for reason in reasons), reasons
