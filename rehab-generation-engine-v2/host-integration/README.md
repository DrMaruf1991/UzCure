# Host integration required by the v2 engine

The engine runs inside a host process (FastAPI app, gunicorn, container). These host files are not
part of the engine closure, but the engine's fixes depend on them when it is deployed.

## rc1-shutdown-drain.patch (W5, RC-1)

Apply to the host backend tree (paths relative to myrehab-backend) before deploying v2:

- `app/main.py` lifespan: call `app.features.plan_generation.jobs.worker.drain_inflight_jobs()` right
  after the dispatcher stops claiming, and cap the shutdown sequence at the drain ceiling + 30 s.
- `start.sh` (`--graceful-timeout 300`) and `deploy/hetzner/compose/app.yml` (api
  `stop_grace_period: 310s`) are no longer patched here: the host carries them itself from
  host 96ee5074 (RC-027), with its own invariant test (tests/scripts/test_deploy_stop_budget_outlasts_the_drain.py)
  and a deploy-time refusal in `myrehab-deploy roll_out`. `/srv/myrehab/infra` is rsynced from the host's
  deploy/hetzner, so a value that existed only in this overlay never reached a live compose file
  (measured 2026-10-08: prod 40 s / 30 s, staging 40 s / 300 s). `minimum-host-commit` names 96ee5074.
- `tests/gates/test_uncertain_process_recovery.py`: SIGTERM case removed (now covered by dur_7).

Without these, a deploy still cancels a running generation after 30 s and the drain never runs; the
SIGKILL/crash half (checkpoint adoption, `candidate_checkpoint.adopt_*`) works without them.
The two host tests in tests/features/plan_generation/jobs/test_shutdown_drains_running_generations.py
are deselected in v2 and must pass in the host tree.

## w6-host-tests.patch (W6, DC-2 / DB-1)

Two host tests assert behaviour the v2 engine changes and must be updated together with it:
`tests/api/test_inbox_unified.py` (completion notices carry no patient name) and
`tests/unit/test_rehab_session_plan_link.py` (erasure order). Without the patch both fail in the
assembled backend; with it, 47 passed (measured on the assembled candidate, 2026-10-04).

## dd3-registry-clinical-metadata.patch (DD-3 / OM-65 / G-D7)

`start.sh`: after `provision_canonical_registry`, run `python -m app.services.registry_clinical_metadata --apply`
(fatal on failure, like the provisioning and seed steps). The registry's clinical metadata (phases, conditions,
contraindications, precautions, default dose, dose ranges, equipment, supervision) is pinned repository data,
`data/registry-import/exercise_registry_clinical_metadata.csv` (1,473 identities, built from
app/services/registries/*.py exactly as the host seeder maps them, `scripts/build_registry_clinical_metadata.py`).
Without the step a rebuilt database holds none: provisioning inserts every identity from the catalogue, which
carries no metadata, and the seeder that follows inserts only missing ids. The step fills only NULL fields and
never overwrites a stored value. Checked offline: the patch applies to host start.sh at 6a240767 and
`bash -n` passes. The 988 identities no repository registry defines get nothing (their metadata, if the
deployed database holds any, is not in any repository file).

## w6-3-notice-readers.patch (W6-3)

Notices are stored without the patient's name (v2 writers + alembic v1184); the four host
readers that show them -- `app/api/endpoints/doctor_notifications.py` (bell, incl. per-patient
bundles), `app/api/endpoints/inbox.py`, `app/api/endpoints/patient_notifications.py` and
`app/services/patient_chart_service.py` -- resolve the name from the row's patient_id through
`app.services.notification_identity.PatientNames` at render time. Without the patch these readers
show the literal `{patient_name}`; both halves ship together. Proof in the assembled tree:
`tests/integration/test_w6_3_assembled_notice_readers.py` (3 passed; 3 failed with the patch
reverted), and the assembled notification/inbox/alert/chart suite: 506 passed (2026-10-05).

## e4-2-host-engine-tests.patch (E4-2)

The engine offers only reviewed registry rows (`is_active AND approval_status = 'approved'`, v1157). The
host test `tests/features/plan_generation/infrastructure/test_fixture_targets_the_real_seeded_registry.py`
seeds the legacy 1,473 rows with `seed_exercises`, which writes no status, and then asserted targeting
found rows: in the assembled tree it failed on SQLite and PostgreSQL alike. The patch approves the
seeded rows, as review would, because the test is about targeting the reviewed registry.
`assemble.sh` also drops three host engine tests that import symbols the engine removed
(`test_evidence_reranker`, `test_local_generation_evidence_seeding`, `test_patient_icd10_wiring`).
With both, the engine suite (`tests/features/plan_generation`) in the assembled tree on the migrated
PostgreSQL schema (`TEST_SCHEMA_SOURCE=migrated`): 1,677 passed, 0 failed, 0 errors (2026-10-05).

## rls-ledger-test-doctors.patch (host test, found 2026-10-05 on PostgreSQL)

`tests/migrations/test_generation_ledgers_rls.py::test_v1132s_own_policies_isolate_the_real_tables`
never reached its assertions on PostgreSQL:
- It inserted jobs for doctors 7 and 8 that do not exist, so `plan_generation_jobs_doctor_id_fkey`
  (v943) refused them.
- Its `strict_v1132` fixture switched strict mode by patching `app.db.rls.strict_rls_enabled`, but
  v1132 now builds its DDL from `alembic/frozen/rls_20261005.py` (DD-9), which reads
  `FEATURE_FLAG_RLS_STRICT` exactly as a deploy does.

The patch seeds the two doctors and sets that variable for the fixture's lifetime. Measured in the
assembled tree on PostgreSQL:
- without the patch: ForeignKeyViolation;
- with only the doctors seeded: "strict, no tenant context sees nothing" fails, 2 rows visible;
- with the patch: 9 passed.

## reviewed-text-chain-host-tests.patch and the re-pinned registry CSV (2026-10-06)

`app.core.exercise_text_catalogue.reviewed_exercise_text()` is v1143 plus every later text migration
(v1156, v1185). Its copies now carry that wording: `data/registry-import/exercise_registry_v5_2461.csv`
(names of PD_BOXING_001 and PD_PWR_MOVES_001; `provision_canonical_registry` writes them into a rebuilt
database after the migrations) and `app/services/registries/*.py` (20 locale texts in 9 exercises). The
CSV's pinned hash (over its CRLF bytes) is therefore `f4d4d8e0...` instead of the host's `ac89f49f...`,
and v2 carries the two host files that pin it, `app/scripts/check_canonical_registry_integrity.py`
(`CATALOGUE_BASELINES`) and `app/scripts/provision_canonical_registry.py` (`CATALOGUE_SHA256`),
otherwise byte-identical to 6a240767. No host module imports them; start.sh and the deploy script run
them (`python -m`), which `scripts/build_host_import_contract.py` now records in the contract as `main`.

The patch changes two host tests in `tests/unit/test_reviewed_exercise_text.py` whose claim was about
v1143 alone but compared with the composed catalogue: the v1143 upgrade test compares with v1143's own
pinned file (`_catalogues()`), and the gate test asserts that after v1143 the gate refuses exactly the
exercises the later text migrations correct and passes once they have run. v2's own guard is
`tests/unit/test_every_copy_carries_the_reviewed_text.py`.

Candidate 46 (2026-10-18): the patch no longer carries its own list of the later text migrations. It
read (v1156, v1185) while `exercise_text_catalogue.LATER_CORRECTIONS` already composed v1226/v1227, so
candidate 45's full host gate failed three tests in this file (20,294 passed / 3 failed) and did not
deploy. The patched test now derives the list from `later_text_revisions()`, and the two English tests
(`test_english_is_the_shipped_english`, `test_the_review_changed_translations_and_never_english`) state
the real invariant: English names never change, and an English instruction changes only through a
recorded correction (`english_corrections()`: exact shipped wording -> reviewed wording), never silently.
v1226/v1227 are written with SQLAlchemy Core like v1156/v1185 so the chain runs on the test database.
`tests/unit/test_later_text_migrations_are_one_enumeration.py` proves the enumeration, the chain and
that this patch derives rather than copies.

## Unrecorded registry safety metadata and the re-pinned clinical metadata CSV (v1186, 2026-10-06)

99 seed entries in `app/services/registries/*.py` stated `"contraindications": ["None"]` and 23 stated
`["None (<qualifier>)"]`; v2's copies no longer state either (the qualifier is appended verbatim to the entry's
precautions), `data/registry-import/exercise_registry_clinical_metadata.csv` is rebuilt from them
(`METADATA_SHA256` 26aa2fa3...), and v1186 stores NULL (not recorded) on those rows plus CR_EXT_MED_DIET_001
(staging-only) while they still hold the placeholder, moving each qualifier to precautions. The overlay must carry
the registries, the CSV and `app/services/registry_clinical_metadata.py` together: the host's own CSV would make
the boot step `registry_clinical_metadata --apply` write the placeholder back into the NULLs v1186 leaves. Host
code that reads a seed entry with `.get("contraindications", [])` (registry_compat, exercise_linker,
ai_exercise_constraint) receives `[]` for these entries; none of their patterns matched the placeholder.

## superseded-plan-not-executable.patch (R2, 2026-10-06)

A delivered revision cleared the replaced plan's `is_current_version` and deleted its future
pending tasks, but the replaced row kept status `active`/`delivered`. Host selectors chose "the
patient's plan" by status: `task_service.generate_tasks_for_patient_date` (approved + `active`, no
current-version predicate) re-created the deleted tasks on every GET /api/tasks/today and hid the
revision's, and `_require_task_execution_allowed` executed them (POST start/complete 200).

v2 half: `app/services/current_plan.py` is the one authority (current version, executable statuses
by default; a caller may narrow the statuses; approval applied by default and switched off only where
the selector never applied it, so no selector's approval behaviour changed), and `plan_writer._mark_delivered_sync` sets a
replaced plan in force (lifecycle `ACTIVE_STATUSES`) to `expired` in the delivery transaction.
Host half (this patch, 23 files): 24 host selectors read through the authority (23 queries holding
24 status predicates, plus the start/complete/skip guard); 9 of them had no current-version
predicate (task generation, the guard, today_tasks, check-in baseline, /exercises, patient
progress, analytics progress summary, adherence-nudge candidates, missing-vitals). v2's
teach_back_catalogue is the 25th. And `patient_plan_access.patient_readable_plans` keeps serving a
delivered-then-expired plan as history (documents list, `/plans/my/current?plan_id=`).
Guard: `tests/integration/test_every_plan_status_selector_is_classified.py` (every status predicate
on RehabPlan is routed or classified with a reason). Proof: `tests/integration/
test_a_superseded_plan_is_not_executable.py` (SQLite and migrated PostgreSQL).

## Assembled-candidate result (old backend 6a240767 + v2 + both patches), Windows, -n 2

Old backend alone: 12,169 passed, 49 failed, 10 errors. Candidate: 12,368 passed, 52 failed, 10 errors.
Candidate-only failures: 3 — the two host tests above (fixed by w6-host-tests.patch) and the v2
clinical-data guard, which in the full backend also scans host modules outside the engine
(patient_vitals, seeds, patient_education_firewall, patient_safety_prefilter, vector_evidence_search).
None of those is on the generation path: the guideline-vector tier is not wired
(evidence_retriever.py build function). The guard's scope is the engine; it passes in v2.

## Host modules kept byte-identical (B2B)

The host imports these engine-tree files, so the overlay keeps them exactly as on main 39ef600:
`app/services/eb_ingestion_service.py`, `app/services/specialty_domains.py`, `app/services/doctor_specialty.py`
(doctor evidence feed, MyHub; owner scope postponed) and `app/services/medication_schedule.py` plus the label
reader in `app/services/prescription_time.py` (patient medication reminders). Host medication rows keep their
reminders exactly as before. The engine path reads only the new structured timing fields
(`structured_timing`, `structured_dose_times`, `punctuated_clock_list`, appended to prescription_time); the
language and clinical-data guards exempt the host symbols keyed (file, symbol), and
tests/independence/test_host_features_stay_outside_the_engine.py proves no plan_generation module imports the
feed modules or calls the label reader.

Not changed, written up for the owner: AI-proposed medication rows now also carry the author's verified
structured timing in `schedule_source_json.source` (doses_per_day, interval_days, weekdays, as_needed,
course_days, open_course). The host reminder parser still reads the frequency label for every row; teaching it
to prefer the structured fields when present is a host change outside this wave.

## host-tests-follow-engine.patch, engine-removed-files.txt and ENGINE_FILES.txt (2026-10-06)

Measured in the assembled tree (host 6a240767 + integ/batch1), every failing host id re-run on the plain host:

- `host-tests-follow-engine.patch` updates four host tests to behaviour the engine replaced on purpose:
  `test_no_paid_dispatch_without_a_ledger.py` (an evaluation's cap is a job's, five requests since 1cec938, not
  six), `test_the_scheduler_has_its_own_pool.py` (`rls_session._strict_enabled` is gone, DA-5: every session
  states what it is), `test_awaited_database_work_stays_off_the_event_loop.py` (no `icd10_code`: the ICD-10 ->
  MeSH branch is gone, E2-3), and `test_rate_limiter_condition.py` (its Redis probe resolved the host "c" over the
  network; the test now stubs the store like its neighbours, so the offline guard has nothing to refuse).
  `w6-host-tests.patch` pins the review notice title with the letter the template carries (U+02BB).
- `engine-removed-files.txt` lists every file the engine deleted since its baseline: `remove` (assemble.sh deletes
  the host copy: tests of removed symbols, the word-list language detector, ...) or `keep` (a host file the
  engine does not carry). `tests/independence/test_every_engine_deletion_is_decided.py` fails on a deletion in
  neither list.
- `ENGINE_FILES.txt` (written by assemble.sh) is the engine commit's file list; the engine guards
  (`tests/_engine_scope.py`) read exactly those files in the assembled tree instead of every host module.

## Minimum host compatibility

The selected engine snapshot declares its minimum host ancestor in `minimum-host-commit`. Assembly refuses older hosts. The host now retires the calendar-driven contextual clinical advice job; its obsolete current-plan patch is removed. Current-plan protections for remaining notification jobs remain applied. Historical engine snapshots without this prerequisite retain their original assembly behavior. Since the removal of the patient consent table (engine v1214, 2026-10-09) the minimum is host 0eca4aaa: an older host still carries tests and readers of the dropped consent table (e.g. test_research_consent_retirement.py).

## Library videos (engine root V1, 2026-10-11)

`library-media-boot-step.patch` adds the engine's `app.scripts.library_media` to the host boot
(after the optional import stages). The boot does only fast, idempotent database work: with
`LIBRARY_MEDIA_ACTOR` set (the staging deploy) `--rights --apply` records the owner's staging-only
video rights and prints the invariant `reviewed offerable rows == resolvable managed objects`;
without it, `--check` only measures the invariant. Video FILE registration never runs in the boot
(root V1-BOOT, staging a9d9869 attempt 2: 959 copies at ~8.3 s each held the boot ~2.2 h and the
deploy rolled back). It is a separate, resumable command, run after the API is healthy and safe
while it serves (no bootstrap lock; one committed unit of work per video; registered rows are
`unchanged` on a re-run):
`python -m app.scripts.library_media --register --doctor-user-id <verified doctor> --clinic-id <clinic> --apply`.
Progress is the readiness payload's `library_media.resolvable` count.
`tests/unit/test_boot_never_registers_library_videos.py` (added by the patch) guards the boot.
A failure is logged, never fatal: an unavailable internal video never blocks generation.

## v-sec-staging-media-alias-closed.nginx.diff (root V-SEC, 2026-10-11)

An EDGE change, not part of the backend image: assemble.sh does not apply it (hence `.nginx.diff`,
not `.patch`). The operator applies it to the host tree (`git apply` from the myrehab-backend root)
and reloads the staging nginx, STAGING edge only:
`deploy/hetzner/nginx/sites/20-staging.conf` closes `location ^~ /media/exercise-videos/`
(`return 404`). That alias answered every registry video to an anonymous request (staging probe
staging-probes/V-SEC: 206 video/mp4 without a login). Demonstrations reach doctors and patients only
through the API's authenticated, authorized routes (`/api/plans/jobs/<job>/media/<asset>/content`,
`/api/registry/video-reviews/<exercise>/content`), which stream the private managed copy the V1
registration made from the same files; the files stay on disk as the registration source.
Production (`10-prod.conf`) is unchanged. Order: deploy the engine (V1 registration + V4 associations)
first, run the library-media deploy step, then apply this patch and reload nginx (`nginx -t` first).
Rollback: `git apply -R` the patch and reload nginx. The engine no longer emits the alias
(`ExerciseLibrary.to_dict`, media responses via `client_safe_media`), tests/unit/test_no_public_exercise_video_alias.py.

## patient360-host.patch (2026-10-18, Patient 360 directive)

`GET /api/doctor-patient/patient/{id}/chart` and `GET /api/doctor/patients/{id}/overview` returned the
whole chart and left no access record; `record_phi_read` (hash-chained `audit_logs` row, own commit,
never fatal) was called only by `/api/patients/{id}` and the MDT record. The patch records
`phi.read.patient_chart` / `phi.read.patient_overview` after the ownership check and before any
section is built, and adds `tests/api/test_patient_chart_read_is_audited.py` (one row per read naming
doctor and patient; a refused read records nothing). It also restates the host's
`tests/services/test_patient_chart_context.py` on the contract the engine's chart service states: every
vocabulary field is returned (`present` or `not_recorded`), never omitted. The patch list in `assemble.sh` is now one array
(`HOST_PATCHES`) read by the apply loop and by ASSEMBLY.txt; it was written out twice.

The W6-3 hunk for `app/services/patient_chart_service.py` left `w6-3-notice-readers.patch` the same day:
the engine now owns that file (Patient 360 states every field, identity and care team) with the W6-3
render-time name resolution already applied.
