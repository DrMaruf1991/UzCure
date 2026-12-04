"""Run the platform's REAL candidate pipeline (deployed engine 010720d) offline on a v4 platform-mode result.
The provider answers with the compact_v4 adapters' output; no network, no paid call, nothing written anywhere."""
import asyncio, json, os, sys, traceback
from dataclasses import fields
sys.path[:0] = ["/study/harness", os.environ.get("ENGINE_PATH", "/study/engine"), "/study/v4"]
import tests.conftest  # noqa: F401  hermetic settings (SQLite, placeholder keys)
from app.features.plan_generation.application.ports import RegistryExercise, RegistryPool, EvidenceArticle, LLMResponse
from app.features.plan_generation.application.candidate_runner import run_candidate_generation
from app.features.plan_generation.application.generation_strategy import SINGLE_REQUEST_STAGE, SINGLE_LLM
from app.features.plan_generation.application.plan_presentations import MASTER_CONTRACT
from app.features.plan_generation.policy.bundle import bundle_from_payload
from uzcure_v4 import platform as PL
from uzcure_v4.registry import Registry, rows_from_file

JOB = json.load(open(os.environ["V4_JOB"]))
CASE = open(os.environ["V4_CASE"]).read().strip()
POLICY = bundle_from_payload(json.loads(os.environ["PLAN_V3_POLICY_BUNDLE"]))
REG = Registry(rows_from_file("/study/exercises.jsonl"), None)
EX_FIELDS = {f.name for f in fields(RegistryExercise)}
LOG = {"calls": [], "events": []}


def exercise(row):
    dn, ins = row.get("display_name") or {}, row.get("instructions") or {}
    v = {k: row[k] for k in row if k in EX_FIELDS}
    v.update(exercise_id=row["exercise_id"], canonical_name=row.get("canonical_name") or dn.get("en"),
             display_name_en=dn.get("en"), display_name_ru=dn.get("ru"), display_name_uz=dn.get("uz-Latn") or dn.get("uz"),
             display_name_uz_latn=dn.get("uz-Latn") or dn.get("uz"), display_name_uz_cyrl=dn.get("uz-Cyrl"),
             instructions=dict(ins), has_verified_video=False, video_url=None)
    from dataclasses import MISSING
    for f in fields(RegistryExercise):  # the registry's NULL lists are empty lists to the engine
        if v.get(f.name) is None and (f.default_factory is not MISSING or isinstance(f.default, (tuple, list))):
            v[f.name] = f.default_factory() if f.default_factory is not MISSING else f.default
    return RegistryExercise(**{k: v[k] for k in v if k in EX_FIELDS})


class Repo:
    async def vocabulary(self):
        from app.features.plan_generation.application.ports import RegistryVocabulary
        return RegistryVocabulary(**{f: () for f in RegistryVocabulary._fields})
    async def pool_for(self, **kw):
        ids = sorted({i for v in JOB["offered_by_need"].values() for i in v})
        return RegistryPool([exercise(REG.by_id[i]) for i in ids if i in REG.by_id])
    async def rows_for(self, exercise_ids):
        return {i: exercise(REG.by_id[i]) for i in exercise_ids if i in REG.by_id}
    def __getattr__(self, n):
        raise AttributeError(f"fake registry has no {n!r}")


class Evidence:
    def __init__(self):
        # LIVE: the platform's own post-author searches find nothing here (no network for them); v4's evidence
        # arrives through the compact_v4 offer
        self.pack = [] if os.environ.get("UZCURE_V4_URL") else [EvidenceArticle(**{k: (tuple(v) if isinstance(v, list) else v) for k, v in row.items()
                                        if k in {f.name for f in fields(EvidenceArticle)}})
                     for row in PL.evidence_pack(JOB["evidence"])]
    async def authorize_articles(self, articles, *, storage=False):
        # stands in for the deployment's source-use authority (admits every record here; production checks grants)
        LOG["events"].append({"authorize_articles": len(articles)})
        return list(articles)

    async def retrieve(self, query):
        LOG["events"].append({"retrieve": getattr(query, "query_id", ""), "domain": getattr(query, "domain", "")})
        return list(self.pack)
    async def retrieve_context(self, *a, **k):
        # compact_v4: v4's own retrieved evidence is the pack offered BEFORE the author (the strategy injects it)
        LOG["events"].append({"retrieve_context": len(self.pack)})
        return list(self.pack)


def request_texts(msg):
    return (PL.request_payload(msg).get("shared_context") or {}).get("presentation_texts") or []


class V4Provider:
    async def call_with_tool(self, req):
        stage = str(req.generation_stage)
        msg = req.user_message if isinstance(req.user_message, str) else json.dumps(req.user_message)
        LOG["calls"].append({"stage": stage, "schema_keys": sorted((req.tool_schema or {}).get("properties", {}))})
        if stage in (SINGLE_REQUEST_STAGE, "verify_complete_artifact"):
            # the SAME code the v4 service runs for /platform-answer (uzcure_v4.platform.answer)
            open(f"/out/request_{'single' if stage == SINGLE_REQUEST_STAGE else 'verify_latest'}.json", "w").write(msg)
            out = PL.answer(JOB, REG, stage=stage, user_message=msg, policy_version=POLICY.policy_version,
                            tool_schema=req.tool_schema)
            from jsonschema import Draft202012Validator
            errors = ["/".join(map(str, e.path)) + ": " + e.message[:200]
                      for e in list(Draft202012Validator(req.tool_schema or {}).iter_errors(out["tool_input"]))[:20]]
            if stage == SINGLE_REQUEST_STAGE:
                json.dump(req.tool_schema, open("/out/single_schema.json", "w"))
                LOG["adapter"] = out["report"]
                LOG["single_schema_errors"] = errors
            else:
                json.dump(out["tool_input"], open("/out/verify_answer_latest.json", "w"))
                LOG["verify_schema_errors"] = errors
                LOG["verify_report"] = {**out["report"],
                                        "fidelity_rows": len(out["tool_input"]["presentation_fidelity"]),
                                        "texts": len(request_texts(msg))}
            return LLMResponse(tool_input=out["tool_input"], raw_text="", input_tokens=0, output_tokens=0,
                               cache_read_tokens=0, cache_creation_tokens=0, latency_ms=0, model="v4-replay",
                               estimated_cost_usd=0.0, provider="replay")
        LOG["unanswered_request"] = {"stage": stage, "schema": req.tool_schema, "user_message": msg[:4000]}
        open(f"/out/request_{stage}.json", "w").write(msg)
        raise RuntimeError(f"replay: no answer for stage {stage}")
    async def preflight(self):
        return {"ok": True}
    def get_status_map(self):
        return {}


# compact_v4 (step 2d) supplies the evidence-gap texts' four languages from v4 (PL.gap_presentations) before the
# presentations are derived; emulated here at the same point, nothing else of the pipeline changed.
import app.features.plan_generation.application.candidate_pipeline as CP
_derive = CP.CandidatePipeline._derived_presentations
def _with_gap_texts(outcome, master, requested_language):
    pairs, fid = PL.gap_presentations(JOB)
    sample = next(iter((outcome.presentation_texts or {}).items()), None)
    LOG["presentation_pair_sample"] = [sample[0][:80], sample[1]] if sample else None
    LOG["gap_pairs_added"] = len(pairs)
    outcome.presentation_texts = {**pairs, **dict(outcome.presentation_texts or {})}
    outcome.presentation_fidelity = {**fid, **dict(outcome.presentation_fidelity or {})}
    return _derive(outcome, master, requested_language)
STRATEGY = os.environ.get("V4_STRATEGY", "single_llm")
if STRATEGY == "single_llm":  # compact_v4 supplies the gap texts itself (outcome.uzcure_v4_gap_presentations)
    CP.CandidatePipeline._derived_presentations = staticmethod(_with_gap_texts)

import app.features.plan_generation.application.candidate_runner as CR
_orig = CR.to_generation_outcome
def _spy(outcome, *a, **k):
    LOG["stop"] = {"failure": str(getattr(outcome, "failure", "")), "disposition": str(getattr(outcome, "disposition", "")),
                   "attempted_stage": getattr(outcome, "attempted_stage", ""),
                   "findings": [f for f in (getattr(outcome, "findings", None) or [])],
                   "technical": str(getattr(outcome, "technical_failure", "") or getattr(outcome, "technical", ""))[:1500],
                   "evidence_pack_size": getattr(outcome, "evidence_pack_size", None),
                   "evidence_audit": [r for r in (getattr(outcome, "evidence_query_audit", None) or [])
                                      if isinstance(r, dict) and r.get("kind") in ("prompt_evidence_selection",
                                                                                   "label_context_budget")][:30]}
    gen = _orig(outcome, *a, **k)
    # THE PLATFORM'S OWN TERMINAL OUTCOME: the result the worker would store (worker._outcome_to_result), its
    # completion stamp (record_generation_completion) and terminal_outcome / standing_blockers on it, unchanged.
    try:
        from app.features.plan_generation.jobs.worker import _outcome_to_result
        from app.features.plan_generation.application.generation_completion import record_generation_completion
        from app.features.plan_generation.application.generation_outcome import terminal_outcome
        from app.features.plan_generation.application.approval_readiness import standing_blockers
        result = _outcome_to_result(gen)
        completion = record_generation_completion(result)
        blockers = standing_blockers(dict(result))
        LOG["terminal"] = {
            "outcome": terminal_outcome(result), "completion_state": completion.get("state"),
            "completion": {k: v for k, v in completion.items() if k != "state"},
            "standing_blockers": [b.public() for b in blockers],
            "evidence_unasked": ((result.get("__meta") or {}).get("safety") or {}).get("evidence_unasked"),
        }
        json.dump(result, open("/out/result_latest.json", "w"), default=str)
    except Exception as exc:  # noqa: BLE001 - recorded, never hides the replay result
        LOG["terminal"] = {"error": f"{type(exc).__name__}: {str(exc)[:500]}", "trace": traceback.format_exc()[-1500:]}
    return gen
CR.to_generation_outcome = _spy


async def report(step):
    LOG["events"].append({"step": step})


class OfflineV4Session:
    """compact_v4's session over the RECORDED job: the same PL.offer / PL.answer the service runs, no HTTP."""
    def __init__(self):
        self.job_id, self.offer, self.policy_version, self._paid = None, None, "", False
    async def run(self, case_text, *, target_language, deadline_s):
        LOG["events"].append({"uzcure_v4_run": {"chars": len(case_text), "deadline_s": round(deadline_s)}})
        self.job_id, self.offer = "recorded", {**PL.offer(JOB), "accounting": {"cost_usd": 0.0}}
        return self.offer
    async def answer(self, *, stage, user_message, tool_schema, policy_version):
        from jsonschema import Draft202012Validator
        out = PL.answer(JOB, REG, stage=stage, user_message=user_message, policy_version=policy_version,
                        tool_schema=tool_schema)
        errors = ["/".join(map(str, e.path)) + ": " + e.message[:200]
                  for e in list(Draft202012Validator(tool_schema or {}).iter_errors(out["tool_input"]))[:20]]
        key = "single_schema_errors" if stage == SINGLE_REQUEST_STAGE else "verify_schema_errors"
        LOG[key] = errors
        LOG["calls"].append({"stage": stage})
        if stage != SINGLE_REQUEST_STAGE:
            LOG["verify_report"] = out["report"]
        return out
    def take_job_cost(self):
        return {}


SESSION = None
LLM = V4Provider()
if STRATEGY == "compact_v4":
    from app.features.plan_generation.infrastructure.uzcure_v4_service import UzcureV4Provider, UzcureV4Session
    if os.environ.get("UZCURE_V4_URL"):  # LIVE: the real HTTP session against the running v4 service (a paid v4 job)
        SESSION = UzcureV4Session(os.environ["UZCURE_V4_URL"], os.environ.get("UZCURE_V4_TOKEN", ""))
        _answer = SESSION.answer

        async def _logged_answer(**kw):
            out = await _answer(**kw)
            LOG["calls"].append({"stage": kw["stage"], "report": out.get("report")})
            return out
        SESSION.answer = _logged_answer
    else:
        SESSION = OfflineV4Session()
    LLM = UzcureV4Provider(SESSION)

try:
    out = asyncio.run(run_candidate_generation(
        **({"uzcure_v4": SESSION} if SESSION is not None else {}), llm=LLM, evidence_retriever=Evidence(), exercise_repo=Repo(), policy=POLICY, case_text=CASE,
        target_language="uz", source_ids=["case_history"], source_texts={"case_history": CASE},
        subject={"patient_id": None, "clinic_id": None, "doctor_id": None, "job_id": "v4-replay"},
        report_progress=report, generation_strategy=STRATEGY, presentation_contract_version=MASTER_CONTRACT))
    meta = out.safety_meta or {}
    if SESSION is not None and hasattr(SESSION, "accounting"):
        LOG["uzcure_v4"] = {"job_id": SESSION.job_id, "accounting": SESSION.accounting}
    LOG["result"] = {"verdict": str(out.verdict), "escalation": out.escalation_level,
                     "phases": len(out.plan.phases), "exercises": sum(len(p.exercises) for p in out.plan.phases),
                     "meds": len(out.plan.medication_schedule), "alerts": len(out.plan.safety_alerts),
                     "doctor_draft": meta.get("doctor_draft"), "meta_keys": sorted(meta)[:60]}
except Exception as e:  # noqa: BLE001
    LOG["error"] = f"{type(e).__name__}: {e}"[:2000]
    LOG["trace"] = traceback.format_exc()[-4000:]
json.dump(LOG, open("/out/replay_log.json", "w"), ensure_ascii=False, indent=1, default=str)
print(json.dumps({k: LOG.get(k) for k in ("error", "result", "adapter")}, ensure_ascii=False, default=str)[:3000])
print("calls:", [c["stage"] for c in LOG["calls"]])
print("steps:", [e.get("step") for e in LOG["events"] if e.get("step")])
