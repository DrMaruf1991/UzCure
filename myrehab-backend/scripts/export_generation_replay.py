"""Export one job's recorded model calls as a replay fixture (G0, spec §31).

    python scripts/export_generation_replay.py <job_id> <out.json> [--no-artifacts]

Reads `plan_generation_calls` through the ORM (so the encrypted request and
response artifacts are decrypted with the running key), and writes a JSON
fixture that `ScriptedLLMProvider.from_fixture` consumes. Run it where the
database and ENCRYPTION_KEY_V1 are configured (the app container or a shell
with the same environment); the output is PHI and belongs in the protected
artifact store, never in the repository.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path


def main(argv: list[str]) -> int:
    if len(argv) < 3:
        print(__doc__)
        return 2
    job_id, out = argv[1], Path(argv[2])
    with_artifacts = "--no-artifacts" not in argv
    from app.db.database import SessionLocal
    from app.models.plan_generation_call import PlanGenerationCall

    db = SessionLocal()
    try:
        rows = (
            db.query(PlanGenerationCall)
            .filter(PlanGenerationCall.job_id == job_id)
            .order_by(PlanGenerationCall.attempt_no, PlanGenerationCall.call_index)
            .all()
        )
        calls = []
        for r in rows:
            calls.append(
                {
                    "attempt_no": r.attempt_no,
                    "call_index": r.call_index,
                    "stage": r.stage,
                    "prompt_sha": r.prompt_sha,
                    "outcome": r.outcome,
                    "provider": r.provider,
                    "model": r.model,
                    "routing_tier": r.routing_tier,
                    "reasoning_effort": r.reasoning_effort,
                    "deadline_s": r.deadline_s,
                    "max_output_tokens": r.max_output_tokens,
                    "input_tokens": r.input_tokens,
                    "cached_tokens": r.cached_tokens,
                    "output_tokens": r.output_tokens,
                    "reasoning_tokens": r.reasoning_tokens,
                    "latency_ms": r.latency_ms,
                    "estimated_cost_usd": float(r.estimated_cost_usd or 0),
                    "error_class": r.error_class,
                    "request_json": r.request_json if with_artifacts else None,
                    "response_json": r.response_json if with_artifacts else None,
                }
            )
    finally:
        db.close()
    out.write_text(
        json.dumps({"job_id": job_id, "calls": calls}, ensure_ascii=False, indent=1),
        encoding="utf-8",
    )
    print(f"wrote {len(calls)} calls for job {job_id} -> {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
