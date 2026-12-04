# Staging release of the assembled v2 backend (API only)

Used for the 2026-10-06 staging release of v2 `2446b3d` (host 6a240767). Copy the assembled
tarball and these files to `/srv/myrehab/tmp/` on `uzcure-prod`, set `COMMIT`/`SRC`/`TGZ` in
`api-only-staging-v2.sh`, run it as root. Mobile is never recreated.

- `precheck-faithful.sh`: before the switch, boots the candidate on a copy of the live database
  taken now, with the live owners and roles (`myrehabadmin` migrates, `myrehab_app` serves), and
  requires every boot step to succeed and the registry gate to pass with 0 errors. A superuser
  copy hides ownership refusals; this one reproduced the live one exactly
  (`must be owner of function enforce_generation_settlement_authority`).
- `align-guard-ownership.sql`: operator step (as `postgres`). On staging, v1146 and v1149 were
  applied by a superuser, so `generation_operations`, its `admission_config` table and the
  functions `generation_admission_configuration`, `check_generation_admission` and
  `enforce_generation_settlement_authority` belonged to `postgres`; v1150 and v1182 redefine them
  as the migration role, which owns every other application object
  (`deploy/hetzner/bootstrap/db-roles.sh`). `restore-guard-ownership.sql` is its exact inverse,
  run on rollback while the database is still at v1149.
  Measured on the faithful copy: without the step the boot fails at v1150; with it, v1149 ->
  v1185, all boot steps exit 0, gate pass, 0 errors, and `check_generation_admission` answers
  `available` for the API role.
- The candidate's registry gate on the not-yet-migrated live database is not a valid pre-check
  for a commit that ships text migrations (v1156, v1185): it refuses exactly the rows those
  migrations correct. The gate runs on the migrated copy before the switch and, with
  `--check-media`, on the live container after it.
- `v2-rehearse-catalogue.sh`: restore of the newest staging dump plus an empty-database boot.
  An empty database stops at `provision_canonical_registry` by design (exit 2 until a clinician
  approves the registry); its text kinds were 0.
- `login-faithful.sh <image>`: sign-in for the 6 demo roles (button and password) through the
  real API server of an image, on a copy of live with the live roles. The password is a throwaway
  set on the copy only. 2446b3d: nurse/patient/caregiver button 503 and password sessions with no
  clinic; 90eef86 (`login-clinic-context.patch`): all 200, clinic 1.
