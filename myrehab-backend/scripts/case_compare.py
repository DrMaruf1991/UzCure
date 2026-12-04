"""Run plan-v2 generation against golden cases and compare Claude vs OpenAI.

Calls the use case directly (bypasses HTTP/job-queue) so we can swap LLM
providers between runs without restarting the server.
"""

from __future__ import annotations

import asyncio
import json
import os
import sys
import time
from pathlib import Path
from typing import Any

import httpx

BACKEND_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND_DIR))

CASES_PATH = BACKEND_DIR / "tests/integration/golden_cases/cases.json"
OUT_DIR = BACKEND_DIR / "temps/case_compare"
OUT_DIR.mkdir(parents=True, exist_ok=True)

API = "http://127.0.0.1:8000"


def make_token(user_id: int = 7, clinic_id: int = 1) -> str:
    del user_id, clinic_id
    token = os.getenv("AUTH_TOKEN", "").strip()
    if not token:
        raise RuntimeError("AUTH_TOKEN from a real login/session is required")
    return token


def headers(token: str) -> dict[str, str]:
    return {
        "Authorization": f"Bearer {token}",
        "X-Clinic-Slug": "default",
        "Content-Type": "application/json",
    }


async def run_case(case: dict[str, Any], language: str = "english") -> dict[str, Any]:
    token = make_token()
    body = {
        "patient_id": 1,
        "patient_gender": "male",
        "case_history_text": case["case_history_text"],
        "output_language": language,
        "clinician_override": False,
    }
    async with httpx.AsyncClient(timeout=httpx.Timeout(60.0, read=600.0)) as c:
        t0 = time.time()
        r = await c.post(f"{API}/api/plans/jobs", json=body, headers=headers(token))
        if r.status_code != 202:
            return {"error": f"enqueue {r.status_code}", "body": r.text[:500]}
        job_id = r.json()["job_id"]

        for _ in range(120):
            await asyncio.sleep(2)
            s = await c.get(f"{API}/api/plans/jobs/{job_id}", headers=headers(token))
            if s.status_code != 200:
                return {"error": f"poll {s.status_code}", "body": s.text[:500]}
            data = s.json()
            if data["status"] in ("succeeded", "failed", "cancelled"):
                data["elapsed_s"] = round(time.time() - t0, 1)
                data["job_id"] = job_id
                return data
    return {"error": "timeout", "job_id": job_id}


async def main() -> None:
    cases = json.loads(CASES_PATH.read_text(encoding="utf-8"))
    case_ids = [int(x) for x in (sys.argv[1:] or ["1", "2", "3"])]
    targets = [c for c in cases if c["id"] in case_ids]
    if not targets:
        print(f"No cases match {case_ids}")
        return

    provider = os.getenv("PROVIDER", "claude")
    suffix = provider
    out_path = OUT_DIR / f"run_{suffix}.json"

    runs = []
    for c in targets:
        print(f"[{provider}] case {c['id']}: {c['name']} ...", flush=True)
        res = await run_case(c)
        runs.append({"case": c["id"], "name": c["name"], "result": res})
        if res.get("status") == "succeeded":
            r = res.get("result", {})
            ex_count = len(r.get("exercises", []))
            print(
                f"   ok in {res['elapsed_s']}s  exercises={ex_count}  status={res['status']}",
                flush=True,
            )
        else:
            print(f"   {res.get('status')}  err={res.get('error')}", flush=True)

    out_path.write_text(json.dumps(runs, indent=2, ensure_ascii=False))
    print(f"\nSaved → {out_path}")


if __name__ == "__main__":
    asyncio.run(main())
