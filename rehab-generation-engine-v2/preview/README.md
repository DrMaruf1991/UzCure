# Rehabilitation engine v2 — isolated preview

A native React (TypeScript, Vite) preview of what a doctor sees when the v2 engine generates a
rehabilitation plan: **case input → live progression → plan review workstation**, in English, Russian,
Uzbek (Latin) and Uzbek (Cyrillic).

Every clinical word on these screens comes from a recorded v2 engine run, replayed offline through the
engine's own code. The preview makes **no provider, LLM or network call**, deploys nothing, and saves
nothing: edits, video links and approval live in the browser tab only.

## Run it

```bash
cd preview/web
npm i
npm run dev          # http://127.0.0.1:5199
```

Deep links: `?ui=<en|ru|uz|uz-Cyrl>&plan=<en|ru|uz|uz-cyrl>&screen=<input|progress|plan>`.

| Command | What it does |
|---|---|
| `npm run dev` | Vite dev server on port 5199 |
| `npm run build` | type-check, then a static bundle in `dist/` |
| `npm test` | vitest (jsdom): word rule, progression order, field coverage, Add Video, review state, copy |
| `npm run test:e2e` | Playwright in **Google Chrome** (`channel: "chrome"`): every screen in all four languages, screenshots into `preview/evidence/` |
| `npm run import-copy` | re-import the product's headline copy from `myrehab-frontend` (read only) |

Python checks (from the repository root):

```bash
PYTHONPATH=. python -m pytest preview/tests -p no:cacheprovider -n 0
V2_LIVE_EXPORT=<live export>.json PYTHONPATH=. python -m pytest preview/tests -p no:cacheprovider -n 0   # + determinism
```

## How the fixtures are made

`preview/export_fixtures.py` (run from the repository root with `PYTHONPATH=.`):

```bash
PYTHONPATH=. python preview/export_fixtures.py --live <v2shadow-live-2026-10-04.json>
```

The input is v2's own live staging run of 2026-10-04 (four canonical synthetic cases, one per language;
PHI-adjacent, kept outside the repository). For each job the script:

1. **Replays the pipeline offline** through `candidate_runner.run_candidate_generation`, the function the
   worker calls, with:
   - every model answer = the recorded response of the same stage, in recorded order
     (`tests/replay/staging_corpus.RecordedProvider`; a call the live run never bought raises);
   - the registry pool = the live author request's `registry_candidates` (exactly what was offered),
     completed with the registry's reviewed four-language names and instructions from the repository
     (`alembic/data/registry_exercise_text_v1143.json`) and, for each exercise the live run bound, the
     media facts its own media ledger recorded (registry version, content hash, video status, review
     candidate);
   - the evidence = the live author request's `evidence`, attributed by `query_ids`.
2. **Captures the progression** from the real code: every `report(...)` the pipeline makes (via the
   `report_progress` callback) interleaved with every provider call, in the order the engine performs
   them; the worker's `queued`, `prepare_review` and `done` are added from the job row.
3. **Projects the outcome exactly as the doctor API returns it**: `worker._outcome_to_result`, then the
   real `routes.get_plan_job` handler (job row and call ledger supplied from the live record, the two
   clocks it reads frozen at the recorded completion instant). The patient preview is the engine's own
   `patient_projection.patient_preview` with the real `SqlPlanWriter._media_for_exercise`.
4. **Accounts every physical call** (stage, model, input/cached/output/reasoning tokens, latency, cost)
   from the live ledger rows.
5. **Sanitises**: job ids become `preview-<language>`; `patient_id`, `worker_id`,
   `plan_metadata.patient_name` and `plan_metadata.patient_id` are cleared; the script refuses to write a
   fixture in which a recorded patient name, a name part or a live job id survives.

Proofs recorded in every fixture (`replay_fidelity`) and enforced by `preview/tests`:

- the replayed plan equals the plan the live run delivered (every top-level field except `__meta` and the
  identity fields the worker binds from the patient table);
- the doctor-view projection of the replayed result equals the same projection of the live stored result;
- `poll` round-trips through the route's `JobStatusResponse` unchanged, and `poll.result` is a fixed
  point of `routes._clinical_result_view`;
- two exports in separate processes are byte-identical and equal the committed fixtures.

## What is recorded and what is replayed

| Data | Source |
|---|---|
| Model answers (3 logical calls) | recorded live responses, replayed through the real pipeline |
| Deterministic engine work (gates, binding, verification bookkeeping, findings, projection) | **re-executed** by the engine code on this commit |
| Call start times, latencies, tokens, cost | recorded live ledger |
| Job created / started / completed | recorded live job row |
| Registry retrieval and evidence retrieval durations | recorded live `__meta.safety.segment_seconds` |
| PubMed HTTP counters, retrieval audit, provider leaf ledger, SQL registry targeting observations | recorded live values (`provenance.recorded_not_replayed`): the offline replay performs none of that infrastructure work |
| Evidence titles | the evidence pack the live author was given (the doctor API carries PMIDs only) |
| Clinical stages / lifecycle events | not in the live export: projected empty |
| Registry media content reviews | none (no registry row had passed content review on 2026-10-04) |

### Progression timing

Times are **only** recorded instants and recorded durations, on a base of "milliseconds since the job
was created". Each timeline entry states its source (`recorded:*`, `derived:*` or `order-only:*`). Steps
between two calls with no separate measurement (for example `check_readiness`) are placed at the
previous recorded anchor; the steps with a recorded `segment_seconds` entry (registry and evidence
retrieval) carry that duration. `prepare_review` is placed at claim time + the pipeline's recorded wall
seconds. The replay control (`×1 … ×20`) only scales playback; there are no percentages and no estimates.

### Engine steps and their labels

| Engine step (`PROGRESS_STEPS`) | Shown as |
|---|---|
| `queued` | Queued |
| `prepare_case` | Preparing Context |
| `assess_patient_context` (Call 1) | Understanding Patient |
| `check_readiness` | Checking Readiness and Safety — *not in the owner's list*: the readiness gate and the clinical safety review of Call 1's answer |
| `match_exercises` | Matching Exercises |
| `retrieve_evidence` | Resolving Evidence Gaps |
| `author_grounded_rehabilitation_plan` (Call 2) | Authoring Rehabilitation |
| `validate_prescriptions` | Resolving Instructions (registry instructions bound in the plan language, prescriptions validated) |
| `verify_complete_artifact` (Call 3), `repair_*`, `recheck_*` | Verifying Plan |
| `bind_demonstrations` | Matching Media |
| `prepare_review` | Preparing Doctor Review |
| `done` | Ready for doctor review |

The engine runs media binding **after** verification, so "Matching Media" appears after "Verifying Plan".
"Preparing Monitoring/Safety" has no engine step of its own and is never shown.

## The plan workstation

Sections: Patient/plan context · Plan at a glance · Doctor attention · Clinical context (case facts by IPS
code; `identifier` facts never rendered) · Goals · Phase timeline · Exercise prescriptions · Monitoring ·
Medication considerations · Safety · Diet (only when the plan carries any) · Evidence · Media · Patient
preview · Version/review/approval · Other recorded fields · Job record.

- **Zero silent field loss.** Every leaf of `poll.result` is drawn by a `data-fp="<path>"` element showing
  its value; a leaf no section lays out is listed in "Other recorded fields". `tests/fieldCoverage.test.tsx`
  checks the rendered DOM for all four fixtures (missing, wrong value, or stray paths fail).
- **Media states.** `available` → INTERNAL_VIDEO_AVAILABLE, `not_required` → VIDEO_NOT_REQUIRED,
  `unavailable` → USEFUL_VIDEO_UNAVAILABLE (the engine's `_DELIVERED_MEDIA_STATE`); the media ledger's own
  `DOCTOR_MAY_ADD` and reason codes are shown in the Media section.
- **+ Add video** (USEFUL_VIDEO_UNAVAILABLE): paste a link → validate format and host allow-list →
  preview → the doctor confirms the association → save. The reachability check is **not performed** in
  this offline preview and the screen says so; the preview loads nothing from the linked host.
- **Add / Edit / Delete** on goals, phases, exercises, reassessment, medication schedule, drug
  interactions, safety alerts and diet lists. New items start with the keys of existing ones and empty
  values: the preview never proposes clinical content.
- **Review state machine**: AI draft → in review → approved / rejected (reopen). Every edit is a new
  version. Approval waits until every Doctor Attention item is marked reviewed.
- Finding, escalation, verdict and fact-group headlines are the product's own copy, imported from
  `myrehab-frontend` (`src/i18n/frontend-copy.json` records the source commit).

## Limits

- The preview replays four recorded runs. Editing the case text does not generate anything; the screen
  says so, and Generate replays the recorded run for the selected language.
- Approval, rejection, edits and linked videos are local to the browser tab and vanish on reload.
- The doctor API's `clinical_stages` and `timing.events` are empty: the live export has no
  `plan_generation_events` rows.
- Step placement inside an inter-call gap is order-only where the record has no separate measurement.
- Evidence titles come from the recorded evidence pack, not from the doctor API.
- The live run bound no registry video (none had passed content review), so every exercise shows
  USEFUL_VIDEO_UNAVAILABLE; the INTERNAL_VIDEO_AVAILABLE and VIDEO_NOT_REQUIRED paths are exercised by unit
  tests only.

## Layout

```
preview/
  export_fixtures.py      offline replay + projection -> fixtures
  fixtures/{en,ru,uz,uz-cyrl}.json
  tests/                  pytest: shape, projection, sanitisation, order, determinism
  evidence/*.png          Playwright screenshots (Google Chrome)
  web/                    Vite + React + TS app, vitest and Playwright suites
```
