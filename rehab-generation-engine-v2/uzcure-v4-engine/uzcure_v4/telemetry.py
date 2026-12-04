"""What a job states about its own execution, for the caller's call ledger. Technical facts only: no case text, no
plan text, no step note.

WHY (platform ledger, 2026-11-23): the platform-offer carried `accounting` (job totals) and `engine_version` only, and
the polling payload trims every step to name/status/seconds. The platform therefore could not record which model ran
a stage, how long that stage took or what it cost: 866 + 863 ledger rows of seven days read model "uzcure-v4" with the
~47 ms of the answering HTTP round trip, and the whole job's tokens on the first row. The steps were always recorded
(job["steps"]); this module is the one projection of them that leaves the service.

`kind` is the step's stable machine name (ASSESS, AUTHOR, VERIFY, LOCALIZE, FIDELITY ...), read from the step's own
display name in one place, so a caller never parses display text. A value the job does not hold is None: never
invented.
"""
from __future__ import annotations

import re

CONTRACT = "uzcure-v4-telemetry/1"
# "1. ASSESS (LLM ...)", "5b. REPAIR (...)", "6c. LOCALIZE-FIX uz-Cyrl (5)", "6b. FIDELITY (...) 1/4"
_KIND = re.compile(r"^\s*\d+[a-z]?\.\s*([A-Z][A-Z-]*[A-Z])")
_NUMBERS = ("seconds", "cost_usd", "input_tokens", "cached_tokens", "output_tokens", "reasoning_tokens")
# the model each kind of model step is routed to, by its settings key (engine.V4_CFG + Settings.engine)
STAGE_MODEL_KEYS = {"ASSESS": "assess_model", "AUTHOR": "author_model", "VERIFY": "verify_model",
                    "LOCALIZE": "localize_model", "FIDELITY": "fidelity_model"}


def step_kind(name) -> str | None:
    m = _KIND.match(name) if isinstance(name, str) else None
    return m.group(1) if m else None


def _number(value):
    return value if isinstance(value, (int, float)) and not isinstance(value, bool) and value >= 0 else None


def _label(value) -> str | None:
    """A model or effort the step ran with; "-" marks a code step (no model)."""
    return value if isinstance(value, str) and value and value != "-" else None


def identity(job: dict) -> dict:
    """Which build ran the job: recorded on the job when it was submitted (service.submit)."""
    return {"engine_version": job.get("engine_version"), "instance": job.get("instance"),
            "image_id": job.get("image_id"), "commit": job.get("commit")}


def step_rows(steps) -> list[dict]:
    rows = []
    for s in steps or []:
        if not isinstance(s, dict):
            continue
        rows.append({"kind": step_kind(s.get("name")), "status": s.get("status"),
                     "model": _label(s.get("model")), "effort": _label(s.get("effort")),
                     **{k: _number(s.get(k)) for k in _NUMBERS}})
    return rows


def telemetry(job: dict) -> dict:
    return {"contract": CONTRACT, **identity(job), "queue_seconds": _number(job.get("queue_seconds")),
            "started_at": job.get("started_at"), "finished_at": job.get("finished_at"),
            "steps": step_rows(job.get("steps"))}


def stage_models(cfg: dict) -> dict:
    """The model each kind of model step is routed to under `cfg` (the merged engine configuration)."""
    return {kind: _label(cfg.get(key)) for kind, key in STAGE_MODEL_KEYS.items()}
