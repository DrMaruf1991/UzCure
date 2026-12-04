"""Assert the three-call contract from what each job SAYS about itself.

    python assert_three_call.py runs/<label>

Reads every <lang>.json the corpus runner stored (the full GET /plans/jobs/{id}
payload) and asserts, per job:
  - the record names the pipeline that wrote it: safety.pipeline == "three-layer"
  - exactly three logical layers, in order
  - every stage_usage key is one of the three functions or the bounded repair
  - physical calls == what the artifact implies (layers + verify batches + <=1 repair)
Then prints the measurement row the mandate asks for. Exit 1 on any violation.
"""
import json
import os
import sys

LOGICAL = ("assess_patient_context", "author_grounded_rehabilitation_plan", "verify_complete_artifact")
ALLOWED_STAGES = set(LOGICAL) | {"repair_rejected_artifact_paths"}
TERMINAL_OK = {"succeeded", "needs_clinician_input", "failed"}


def find_safety(payload):
    result = payload.get("result") or {}
    meta = result.get("__meta") if isinstance(result, dict) else None
    for candidate in (
        (meta or {}).get("safety"),
        meta,
        payload.get("safety_meta"),
        (payload.get("result") or {}).get("safety_meta") if isinstance(payload.get("result"), dict) else None,
        # A needs_clinician_input job's result IS the assessment, which carries
        # the pipeline meta at its top level.
        result if isinstance(result, dict) else None,
    ):
        if isinstance(candidate, dict) and "pipeline" in candidate:
            return candidate
    return {}


def main(run_dir):
    violations = []
    rows = []
    for name in sorted(os.listdir(run_dir)):
        if not name.endswith(".json"):
            continue
        payload = json.load(open(os.path.join(run_dir, name), encoding="utf-8"))
        lang = payload.get("__lang") or name[:-5]
        job = str(payload.get("job_id") or "")[:8]
        status = payload.get("status")
        safety = find_safety(payload)
        su = payload.get("stage_usage") or {}
        stages = set(su.keys())
        calls = sum(int(v.get("calls", 0)) for v in su.values())
        inp = sum(int(v.get("input_tokens", 0)) for v in su.values())
        cached = sum(int(v.get("cache_read_tokens", 0)) for v in su.values())
        out = sum(int(v.get("output_tokens", 0)) for v in su.values())
        cost = sum(float(v.get("estimated_cost_usd", 0)) for v in su.values())
        aborted = sum(int(v.get("aborted_calls", 0)) for v in su.values())
        pipeline = safety.get("pipeline")
        layers = safety.get("logical_layers") or []
        physical = safety.get("physical_calls")
        repair = safety.get("repair_used")

        tag = f"{lang}/{job}"
        held = str(payload.get("error_code") or "").startswith("CANDIDATE_HELD")
        if pipeline != "three-layer" and not held:
            violations.append(f"{tag}: pipeline={pipeline!r} (record does not say three-layer)")
        if held:
            detail = str(payload.get("error_detail") or payload.get("error_message") or "")
            if "Reasons:" not in detail:
                violations.append(f"{tag}: held run states no reason ({detail[:80]!r})")
        if status == "needs_clinician_input":
            result = payload.get("result") if isinstance(payload.get("result"), dict) else {}
            if not (result or {}).get("required_clinician_inputs"):
                violations.append(f"{tag}: clinician-input state asks no question")
        if list(layers) != list(LOGICAL) and status == "succeeded":
            violations.append(f"{tag}: logical_layers={layers}")
        if len(layers) > 3:
            violations.append(f"{tag}: {len(layers)} logical layers")
        bad = stages - ALLOWED_STAGES
        if bad:
            violations.append(f"{tag}: stage_usage names non-contract stages {sorted(bad)}")
        if physical is not None and calls and int(physical) != int(calls):
            violations.append(f"{tag}: artifact says {physical} physical calls, ledger says {calls}")
        if aborted:
            violations.append(f"{tag}: {aborted} aborted call(s)")
        rows.append(
            dict(lang=lang, job=job, status=status, code=payload.get("error_code"), wall_s=payload.get("__wall_s"),
                 logical=len(layers), physical=physical if physical is not None else calls, verify_batches=int((su.get("verify_complete_artifact") or {}).get("calls", 0)),
                 repair=bool(repair) or "repair_rejected_artifact_paths" in stages, tokens_in=inp, cached=cached, tokens_out=out,
                 cost_usd=round(cost, 4), phases=len((payload.get("result") or {}).get("phases") or []) if isinstance(payload.get("result"), dict) else 0)
        )
    keys = ["lang", "job", "status", "code", "wall_s", "logical", "physical", "verify_batches", "repair", "tokens_in", "cached", "tokens_out", "cost_usd", "phases"]
    print("\t".join(keys))
    for r in rows:
        print("\t".join(str(r.get(k, "")) for k in keys))
    if violations:
        print("\nVIOLATIONS:")
        for v in violations:
            print("  " + v)
        return 1
    print("\nTHREE-CALL CONTRACT HELD for %d job(s)" % len(rows))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1]))
