# Scripts

Operational and maintenance scripts. `scripts/` ships inside the backend image —
`start.sh` runs `test_migrations.py` on container boot, so do **not** add this
directory to `.dockerignore`.

## Boot / CI
- `test_migrations.py` — validate the Alembic chain (revision-id length, missing parents, head count). Run by `start.sh` on boot and by CI.
- `check_heads.py` — report Alembic heads + merge advice.
- `pre_deploy_check.py` — pre-deploy gate: DB schema, imports, signatures, v6.1 safety guards, multilingual parser.

## Ops
- `create_patient.py` — create/reuse a patient user + enroll into a clinic (+ optional doctor assignment).
- `get_test_token.py` — mint an admin JWT for ad-hoc API calls.
- `rotate_phi_encryption.py` — re-encrypt PHI from `ENCRYPTION_KEY_V1` → `_V2` (key rotation).
- `check_mdt_teleconsult_e2e.py` — live E2E smoke for MDT + meetings + teleconsult flows.

## Dev-only (destructive — local DB)
- `reset_dev_data.py` — wipe doctor/patient/exercise data, keep admins + reference tables.
- `clear_rehab_plans.py` — delete all rehab-plan tables.
- `case_compare.py` — run plan-v2 golden cases, compare Claude vs OpenAI (needs a running backend).

## Usage
```bash
cd myrehab-backend

# Pre-deploy gate (DATABASE_URL for full DB checks):
DATABASE_URL="postgresql://..." python scripts/pre_deploy_check.py

# Create + enroll a patient:
DATABASE_URL="postgresql://..." \
PATIENT_FULL_NAME="Ali Valiyev" \
PATIENT_PHONE="+998901234567" \
CLINIC_ID=1 \
ASSIGN_DOCTOR_ID=42 \
python scripts/create_patient.py

# Live MDT/Teleconsult E2E smoke (running backend + seeded users):
python scripts/check_mdt_teleconsult_e2e.py
```
