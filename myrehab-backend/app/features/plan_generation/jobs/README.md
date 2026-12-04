# Plan generation — Worker

Job-queue execution layer. The route writes a `queued` row; a worker in any api
process claims it, runs the three-layer pipeline, and writes the terminal state.
The caller never blocks.

## Design: PostgreSQL is the queue

- `POST /api/plans/jobs` commits a `queued` row and wakes this process
  (`schedule_job`). Nothing about a job lives only in memory.
- Every api process starts a dispatcher at boot (`start_job_dispatcher`). It polls
  queued ids every 5 s, and at once on a wake, and claims up to `_max_inflight()`
  (derived from the pool budget) with a per-clinic share.
- It claims nothing while the signed clinical policy cannot load: jobs wait
  `queued`, one error line says why, and the next pass tries again (review I1).
- `_run_job` claims with `mark_running` (a fenced `worker_id`, `attempt_count`
  + 1), then heartbeats every 30 s. A beat that finds the claim gone abandons the
  run, so a displaced worker stops paying.
- Completed layers are checkpointed; a resume or a doctor's retry (C5) replays
  them unless the prompt contract changed (`CONTRACT_CHANGED`).
- Shutdown releases this process's jobs as `queued` / `awaiting_restart`
  without spending an attempt.
- `_sweep_loop` runs every 60 s: a `running` row whose heartbeat is older than
  180 s is re-queued (after `MAX_ATTEMPTS` = 3 it fails `PROCESS_RESTART`), but
  only once this process has seen the database reachable for that window. It
  also repairs stuck approvals and completion notices. It is the only recovery;
  there is none at boot.

## Lifecycle

```
POST /api/plans/jobs ─▶ queued ─(claim)─▶ running ─┬─▶ succeeded ─▶ approved ─▶ delivered
                          ▲                        ├─▶ needs_clinician_input
                          └── stale beat, shutdown ┤─▶ failed    (retry: same job, new episode)
                                                   └─▶ cancelled (DELETE while queued or running)
A doctor can reject a succeeded job.
```

## Error states

| Path | `error_code` | Retryable |
|---|---|---|
| Watchdog (`_JOB_WATCHDOG_CEILING_S` = 900, bounded by the three-layer budget) | `JOB_TIMEOUT` | yes |
| Database unreachable past the outage retry | `DATABASE_UNAVAILABLE` | yes |
| Stale heartbeat after `MAX_ATTEMPTS` | `PROCESS_RESTART` | yes |
| `DomainError` raised by the pipeline | its code | by its class |
| Anything else | `UNEXPECTED_ERROR` | no |

Every terminal write is fenced on the claim and retried through a database
outage (`retry_db_outage`). `generation_episode.public_failure` decides
`retryable`.

## Observability

One line per terminal state (`plan_v2_job_done`, `_timeout`, `_domain_error`,
`_needs_clinician_input`, `_unexpected_error`), one dispatcher line a minute
(`plan_job_dispatch_poll`), and `generation_condition` per terminal job. PHI is
never logged.

## Testing

```bash
.venv/bin/python -m pytest tests/features/plan_generation/jobs -p no:cacheprovider
```
