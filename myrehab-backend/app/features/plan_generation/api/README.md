# Plan generation API

Job-queue pattern. POST returns instantly with `job_id`; client polls until terminal state.

## Endpoints

### `POST /api/plans/jobs`

**Status (program C6):** 202 Accepted for a new job, and for a replay (`"replayed": true`: an identical request, or a key that already names this request, answers the original job). 200 with `"joined": true` when this doctor's generation for the patient is already queued or running; that job answers. Anything else is an error below.

**Auth:** `Bearer <jwt>` + `X-Clinic-Slug` (or `X-Clinic-ID`) header. Doctor role + verified.

**Headers:**
- `Authorization: Bearer ...` — JWT, role=doctor, is_verified=true
- `X-Clinic-Slug: <slug>` (or `X-Clinic-ID: <id>`)
- `Idempotency-Key: <opaque>` (optional) — same key + same content + same doctor → the original job (`replayed`). The same key with different content → 409 `SUBMISSION_INTENT_CONFLICT`. `GET /api/plans/job-receipts/{patient_id}` with the key recovers a lost acknowledgement.

**Body** (`application/json`):
```json
{
  "patient_id": 42,
  "patient_gender": "female",
  "case_history_text": "72-year-old female, post-TKR rehab...",
  "document_id": null,
  "output_language": "uzbek",
  "clinician_override": false
}
```

`case_history_text` is required (20–50 000 chars, stripped). Other fields optional.

**Response:**
```json
{ "job_id": "1eff40b9...", "status": "queued", "replayed": false, "joined": false }
```

**Rate limit:** none, deliberately (routes.py): a doctor generating plans is doing their job.

**Errors:**
| Code | When |
|---|---|
| 401 | Missing/invalid JWT |
| 403 | Doctor not verified, or the patient is not assigned to them |
| 409 | `PATIENT_GENERATION_IN_PROGRESS`: another doctor's generation for this patient is queued or running |
| 409 | `SUBMISSION_INTENT_CONFLICT`: this Idempotency-Key already names different content |
| 422 | Body validation failed (extra field, length, enum), or an attached document is not this patient's |
| 503 | `CLINICAL_POLICY_NOT_APPROVED`: the signed clinical policy is not loaded |

---

### `GET /api/plans/jobs`

Returns the verified doctor's own jobs in the active clinic. The clinical-review
Inbox uses `status=succeeded`: approval/rejection changes the stored status, so
reviewed jobs are not included in that filter.

**Filters:** `status` (job-status enum), `patient_id` (positive integer), and
`verdict` (clinical-verdict enum). `limit` defaults to 24 and is bounded to
1–100. Pass the opaque `next_cursor` back as `cursor` to fetch the next page.
The legacy non-negative `offset` remains supported, but combining it with a
cursor returns 422.

**Ordering and consistency:** `(created_at DESC, job_id DESC)`. The unique ID
tie-breaker makes equal timestamps deterministic. Cursor requests use this pair
as a keyset boundary, so new jobs arriving above the first page cannot duplicate
or displace rows in an in-progress traversal. `total` is the current count of
the complete authorized and filtered scope, not the number below the cursor.

```json
{
  "items": [{ "job_id": "...", "status": "succeeded", "created_at": "..." }],
  "total": 31,
  "limit": 24,
  "has_next": true,
  "next_cursor": "eyJhdCI6..."
}
```

When `has_next` is false, `next_cursor` is null. A malformed cursor or one
created under different filters returns 422; clients must reset their cursor
when filters change.

---

### `GET /api/plans/jobs/{job_id}`

**Status:** 200 / 304 / 404

**Auth:** same as POST. Job is tenant-scoped: a job created in clinic A cannot be read from clinic B (returns 404), and only the doctor who owns it, while still assigned to the patient.

**Response (program C3; abridged):**
```json
{
  "job_id": "...",
  "status": "queued|running|succeeded|failed|needs_clinician_input|cancelled|approved|rejected|delivered",
  "progress_step": "queued|assess_patient_context|retrieve_evidence|author_grounded_rehabilitation_plan|verify_complete_artifact|repair_rejected_artifact_paths|awaiting_restart|resuming_after_restart|done",
  "phases": [{ "id": "understanding|constructing|verifying", "state": "pending|active|done|failed|skipped" }],
  "result": { /* the plan when succeeded; the assessment plus "hold" when needs_clinician_input */ } | null,
  "error_code": "..." | null,
  "failure_class": "transient|validation|clinical|data" | null,
  "outcome_kind": "technical|clinical" | null,
  "retryable": true | false | null,
  "server_time": "ISO 8601",
  "poll_after_ms": 2000
}
```

`result` never carries a model or provider name, a token count or a cost, at any depth; `stage_usage` carries calls and latency only.

**Polling:** send the last `ETag` as `If-None-Match`; an unchanged job answers 304 with no body. Poll again after `poll_after_ms`, which is absent once the job cannot change. A failed job with `retryable: true` can be retried in place: `POST /api/plans/jobs/{job_id}/retry` (C5).

---

### `DELETE /api/plans/jobs/{job_id}`

**Status:** 200 / 409

Cancels a `queued` or `running` job. Already-terminal jobs return 409.

**Response:**
```json
{ "job_id": "...", "status": "cancelled" }
```

---

### Approval lifecycle

- `POST /api/plans/jobs/{job_id}/approve` — doctor approves; backend persists the plan, returns `plan_id`.
- `POST /api/plans/jobs/{job_id}/reject` — doctor rejects with reason.
- `POST /api/plans/jobs/{job_id}/edit` — doctor saves edited result back onto the job.
- `POST /api/plans/{plan_id}/deliver` — releases approved plan to patient view.

---

## Status code matrix

| Path | Domain error | HTTP |
|---|---|---|
| (any) | `PatientNotFound` | 404 |
| (any) | `TenancyViolation` | 403 |
| (any) | `PlanLimitExceeded` | 409 |
| (any) | `SafetyVerdictBlocked` | 422 |
| (worker) | `SchemaValidationError` | 502 (in job result) |
| (worker) | `LanguageComplianceError` | 502 (in job result) |
| (worker) | `LLMUpstreamError` | 502 (in job result) |

The pipeline raises domain errors; the HTTP layer (`api/exception_handlers.py`) maps them. Worker-side errors land in `job.error_code` / `job.error_message` and the GET endpoint surfaces them.

## Observability

Every state transition logs JSON-structured events with `job_id`, `verdict`, `tokens_in`, `tokens_out`, `cost_usd`, `latency_ms`. PHI is forbidden in logs.

## Frontend integration

- `services/doctor.service.ts`: `enqueueGeneratePlan`, `getPlanJobStatus`, `cancelPlanJob`
- Hook: `useEnqueuePlanJob` (mutation) + `usePlanJobStatus(jobId)` (query)
- See dashboard repo `src/features/doctor/rehab-plans/`.
