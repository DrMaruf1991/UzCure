"""Fixture provider result persists outside the worker before a forced process loss."""

import asyncio
import json
import os
from dataclasses import asdict
from pathlib import Path

from tests.gates import _fault_server

original_install = _fault_server.install


def install(faults):
    original_install(faults)
    from app.db.database import SessionLocal
    from app.features.plan_generation.application import spend_ledger
    from app.features.plan_generation.infrastructure.fixture_provider import FixtureLLMProvider
    from app.models.plan_generation_call import PlanGenerationCall

    original = FixtureLLMProvider.call_with_tool

    async def call(self, request):
        answer = await original(self, request)
        if request.generation_stage == "author_grounded_rehabilitation_plan":
            with SessionLocal() as db:
                row = db.get(PlanGenerationCall, spend_ledger._PHYSICAL_CALL_ID.get())
                receipt = {
                    "response": asdict(answer),
                    "call_id": row.id,
                    "job_id": row.job_id,
                    "attempt_no": row.attempt_no,
                    "reservation_token": row.reservation_token,
                }
            path = Path(os.environ["GATE_PROVIDER_RECEIPT"])
            path.write_text(json.dumps(receipt), encoding="utf-8")
            # This file is independent fixture-provider evidence, not a generated
            # settlement. The worker cannot finalize its SQL receipt before death.
            await asyncio.sleep(120)
        return answer

    FixtureLLMProvider.call_with_tool = call


if __name__ == "__main__":
    _fault_server.install = install
    raise SystemExit(_fault_server.main())
