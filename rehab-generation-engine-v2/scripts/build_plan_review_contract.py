"""Write the published plan-review contract: JSON Schemas and synthetic fixtures.

    python scripts/build_plan_review_contract.py          # write
    python scripts/build_plan_review_contract.py --check  # exit 1 on drift

contract/plan-review.schema.json     GET /plans/jobs/{id} (JobStatusResponse,
                                     `review` and `timing` typed)
contract/refusal-envelope.schema.json  the 409 body of every review refusal
contract/fixtures/jobs/<name>.json   the real GET response for each synthetic
                                     scenario (tests/features/plan_generation/
                                     contract/scenarios.py), through the real
                                     router; volatile values (clock times, the
                                     approval-date default) are fixed
contract/fixtures/refusals/<REASON>.json  one envelope per ApprovalRefusal member
                                     and CRITICAL_ACK_REQUIRED

No PHI: every scenario is synthetic. No provider call, no network.
"""

from __future__ import annotations

import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CONTRACT = ROOT / "contract"
FIXED_TIME = "2026-10-06T00:00:00+00:00"
FIXED_DATE = "2026-10-06"


def _dump(value) -> str:
    return json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True) + "\n"


def schemas() -> dict[str, str]:
    from pydantic import TypeAdapter

    from app.features.plan_generation.api.review_schemas import RefusalEnvelope
    from app.features.plan_generation.api.schemas import JobStatusResponse

    job = JobStatusResponse.model_json_schema(mode="serialization")
    job["$schema"] = "https://json-schema.org/draft/2020-12/schema"
    job["$id"] = "plan-review.schema.json"
    refusal = TypeAdapter(RefusalEnvelope).json_schema(mode="serialization")
    refusal["$schema"] = "https://json-schema.org/draft/2020-12/schema"
    refusal["$id"] = "refusal-envelope.schema.json"
    refusal["title"] = "RefusalEnvelope"
    return {"plan-review.schema.json": _dump(job), "refusal-envelope.schema.json": _dump(refusal)}


def _timing(exceeded: bool) -> dict:
    """The timing block for a fixture: generation_timing over fixed transitions."""
    from app.features.plan_generation.application.generation_timing import generation_timing

    t0 = datetime(2026, 10, 6, tzinfo=timezone.utc)
    end = t0 + timedelta(seconds=300 if exceeded else 140)
    events = [
        {"id": 1, "at": t0, "event_type": "enqueued", "from_state": "created", "to_state": "queued"},
        {"id": 2, "at": t0 + timedelta(seconds=1), "event_type": "claimed", "from_state": "queued", "to_state": "running"},
        {"id": 3, "at": end, "event_type": "succeeded", "from_state": "running", "to_state": "succeeded"},
    ]
    return generation_timing(created_at=t0, completed_at=end, status="succeeded", events=events,
                             manual_retry_event="manual_retry")


def _fix_volatile(value, key: str = ""):
    if isinstance(value, dict):
        return {k: _fix_volatile(v, k) for k, v in value.items()}
    if isinstance(value, list):
        return [_fix_volatile(v, key) for v in value]
    if isinstance(value, str) and (key.endswith("_at") or key == "server_time"):
        return FIXED_TIME
    if key == "date" and isinstance(value, str):
        return FIXED_DATE
    return value


def job_fixtures() -> dict[str, str]:
    import pytest

    from app.features.plan_generation.application.review_contract import build_review
    from tests.features.plan_generation.api import review_route_harness as harness
    from tests.features.plan_generation.contract.scenarios import SCENARIOS, result_of, route_client

    out: dict[str, str] = {}
    patch = pytest.MonkeyPatch()
    try:
        client, factory = route_client(patch)
        for s in SCENARIOS:
            job_id = f"fixture-{s.name}"
            harness.add_job(factory, job_id=job_id, result=result_of(s), status=s.status,
                            edit_count=s.edit_count, request_payload={"output_language": s.language})
            response = client.get(f"/api/plans/jobs/{job_id}")
            assert response.status_code == 200, (s.name, response.text)
            body = response.json()
            if not s.via_route:
                # A state the SQLite harness cannot hold (a superseded episode):
                # the same read with that state, its review from the same builder.
                body["episode_status"] = s.episode_status
                body["review"] = build_review(status=s.status, episode_status=s.episode_status,
                                              edit_count=s.edit_count, result=result_of(s),
                                              view=body["result"])
            body["timing"] = _timing(s.slo_exceeded)
            body["fixture"] = {"scenario": s.name, "first_blocker": s.first, "via_route": s.via_route}
            out[f"fixtures/jobs/{s.name}.json"] = _dump(_fix_volatile(body))
    finally:
        patch.undo()
    return out


_SAMPLE_DETAILS = {
    "PresentationDetails": {"language": "ru", "state": "MISSING"},
    "HeldSentencesDetails": {"language": "uz", "paths": ["phases.0.goal"]},
    "StatusDetails": {"status": "running"},
    "EpisodeDetails": {"episode_status": "superseded"},
    "RevisionDetails": {"current_revision": 2, "reviewed_revision": 1},
    "PathsDetails": {"paths": ["phases.0.goal"]},
    "PathDetails": {"path": "phases.0.exercises.0"},
    "VerdictDetails": {"verdict": "insufficient_information"},
    "CodesDetails": {"codes": ["SOURCE_PREPARATION_REDACTION"]},
    "ViolationsDetails": {"violations": ["language_inconsistent"]},
    "FindingIdsDetails": {"finding_ids": ["0a1b2c3d4e5f"]},
    "ValidationDetails": {"loc": ["phases", "0", "exercises"], "type": "missing"},
    "NoDetails": {},
    "OpenDetails": {},
}


def refusal_fixtures() -> dict[str, str]:
    from app.features.plan_generation.api.review_schemas import REFUSAL_DETAILS

    return {
        f"fixtures/refusals/{reason}.json": _dump(
            {"code": "JOB_NOT_APPROVABLE", "reason": reason, "message": reason,
             "details": _SAMPLE_DETAILS[model.__name__]}
        )
        for reason, model in REFUSAL_DETAILS.items()
    } | {
        "fixtures/refusals/CRITICAL_ACK_REQUIRED.json": _dump(
            {"code": "CRITICAL_ACK_REQUIRED", "reason": "CRITICAL_ACK_REQUIRED",
             "message": "CRITICAL_ACK_REQUIRED", "details": {}}
        )
    }


# The distributions whose versions decide the generated bytes. The contract is what the DEPLOYED server
# serves, and the deployed image installs requirements.txt; so it is generated only by those versions.
# Measured 2026-10-06: the same models give `"additionalProperties": true` on 7 open objects under pydantic
# 2.13.4 (an unpinned Windows interpreter, where the committed file had been written) and omit it under the
# pinned 2.10.0 (the Linux runtime image): the committed contract was not the deployed server's.
SCHEMA_DISTRIBUTIONS = ("pydantic", "fastapi")


def unpinned() -> list[str]:
    """Each schema distribution whose installed version is not the one requirements.txt pins (and pydantic-core
    not the one that pydantic release requires); empty in the pinned environment."""
    import re
    from importlib.metadata import PackageNotFoundError, requires, version

    pins = dict(re.findall(r"^([A-Za-z0-9_.-]+)==([^\s#;]+)", (ROOT / "requirements.txt").read_text(encoding="utf-8"),
                           re.MULTILINE))
    wanted = {name: pins.get(name) for name in SCHEMA_DISTRIBUTIONS}
    core = [r for r in requires("pydantic") or [] if re.match(r"pydantic[-_]core\s*==", r)]
    wanted["pydantic-core"] = core[0].split("==", 1)[1].split(";")[0].strip() if core else None
    drift = []
    for name, pin in wanted.items():
        try:
            installed = version(name)
        except PackageNotFoundError:
            installed = None
        if pin is None or installed != pin:
            drift.append(f"{name} {installed} (pinned {pin})")
    return drift


def build() -> dict[str, str]:
    drift = unpinned()
    if drift:
        raise SystemExit("the contract is generated only with the deployed image's pinned dependencies "
                         "(pip install -r requirements.txt -r requirements-dev.txt); here: " + ", ".join(drift))
    return {**schemas(), **job_fixtures(), **refusal_fixtures()}


def main(argv: list[str]) -> int:
    sys.path.insert(0, str(ROOT))
    import tests.conftest  # noqa: F401 - the hermetic test environment (no .env, SQLite)

    files = build()
    if "--check" in argv:
        drift = [name for name, text in files.items()
                 if not (CONTRACT / name).exists() or (CONTRACT / name).read_text(encoding="utf-8") != text]
        print("\n".join(drift) or "contract matches")
        return 1 if drift else 0
    for name, text in files.items():
        path = CONTRACT / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8", newline="\n")
    print(f"wrote {len(files)} files under {CONTRACT}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
