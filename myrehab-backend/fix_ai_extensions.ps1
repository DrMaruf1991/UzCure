# =====================================================================
# Fix /admin/drug-oracle/ai-extensions — HTTP 500 (ProgrammingError)
#
# ROOT CAUSE (verified): the handler runs JSONB SQL operators
#   (j.result_json->'drug_interactions')::jsonb  +  jsonb_array_elements(...)
# on `result_json`, which is an EncryptedJSON column (stored as encrypted
# LargeBinary). Postgres cannot apply `->` to ciphertext -> ProgrammingError.
# The ORM, however, AUTO-DECRYPTS result_json to a dict on attribute access.
#
# FIX: replace the raw-SQL CTE with a Python aggregation that reads the
# decrypted result_json. Mirrors the original SQL semantics exactly
# (filter status='succeeded' + completed_at window; group by title/severity/
# description; count fires; max(completed_at); sort fire_count desc; limit 200).
# Verified in isolation: dup-aggregation, drug-name extraction, None/non-list
# guards, and AiExtensionsResponse model validation all pass.
#
# This script is idempotent: it detects whether the fix is already applied and
# skips if so. It edits ONLY the handler body + adds one import.
#
# USAGE:
#   cd G:\NewMyRehab\backend
#   powershell -ExecutionPolicy Bypass -File fix_ai_extensions.ps1
# Then: git diff, commit, push.
# =====================================================================

$ErrorActionPreference = "Stop"
$file = "app\features\admin_drug_oracle\api\routes.py"

if (-not (Test-Path $file)) {
  Write-Host "ERROR: $file not found. Run from G:\NewMyRehab\backend" -ForegroundColor Red
  exit 1
}

# Read the whole file preserving content
$content = [System.IO.File]::ReadAllText((Resolve-Path $file))

# --- idempotency check ---
if ($content.Contains("# [FIX] ai-extensions: decrypt-in-Python aggregation")) {
  Write-Host "Already applied (marker found). No changes made." -ForegroundColor Yellow
  exit 0
}

# --- 1. Add the PlanGenerationJob + datetime imports (after the get_db import) ---
$importAnchor = "from app.db.database import get_db"
if (-not $content.Contains($importAnchor)) {
  Write-Host "ERROR: import anchor not found ('$importAnchor'). Aborting (no changes)." -ForegroundColor Red
  exit 2
}
$importAdd = @"
from app.db.database import get_db
from app.models.plan_generation_job import PlanGenerationJob
from datetime import datetime, timedelta, timezone
"@
# only add if not already imported
if (-not $content.Contains("from app.models.plan_generation_job import PlanGenerationJob")) {
  $content = $content.Replace($importAnchor, $importAdd)
}

# --- 2. Replace the handler body (the SQL block + return) ---
# Match from `    rows = db.execute(` through the closing of the return-comprehension.
# We replace the entire block between the docstring close and the final `    )` of
# the AiExtensionsResponse(...) return.

$oldBlock = @'
    rows = db.execute(
        text(
            """
            WITH ext AS (
              SELECT j.id AS job_id,
                     j.completed_at,
                     di
                FROM plan_generation_jobs j
                JOIN LATERAL jsonb_array_elements(
                  COALESCE((j.result_json->'drug_interactions')::jsonb, '[]'::jsonb)
                ) AS di ON TRUE
               WHERE j.status = 'succeeded'
                 AND j.completed_at > NOW() - (:days || ' days')::interval
            )
            SELECT (di->>'title') AS title,
                   COALESCE((di->>'severity'), 'OK') AS severity,
                   '' AS drug_name,
                   (di->>'description') AS description,
                   COUNT(*) AS fire_count,
                   MAX(completed_at) AS last_seen_at
              FROM ext
             GROUP BY 1, 2, 3, 4
             ORDER BY fire_count DESC, last_seen_at DESC
             LIMIT 200
            """
        ),
        {"days": days},
    ).fetchall()

    return AiExtensionsResponse(
        items=[
            AiExtensionRow(
                drug_name=r.drug_name or _drug_name_from_title(r.title or ""),
                severity=r.severity or "OK",
                title=r.title or "",
                description=r.description or "",
                fire_count=int(r.fire_count or 0),
                last_seen_at=r.last_seen_at.isoformat() if r.last_seen_at else "",
            )
            for r in rows
        ]
    )
'@

$newBlock = @'
    # [FIX] ai-extensions: decrypt-in-Python aggregation.
    # result_json is an EncryptedJSON column (encrypted at rest), so it CANNOT be
    # queried with Postgres JSONB operators (the old SQL `->`/jsonb_array_elements
    # raised ProgrammingError on ciphertext). The ORM auto-decrypts result_json to
    # a dict on access, so we filter on plain columns and aggregate in Python.
    cutoff = datetime.now(timezone.utc) - timedelta(days=days)
    jobs = (
        db.query(PlanGenerationJob)
        .filter(
            PlanGenerationJob.status == "succeeded",
            PlanGenerationJob.completed_at.isnot(None),
            PlanGenerationJob.completed_at > cutoff,
        )
        .all()
    )

    agg: dict[tuple, dict] = {}
    for job in jobs:
        data = job.result_json or {}
        if not isinstance(data, dict):
            continue
        interactions = data.get("drug_interactions") or []
        if not isinstance(interactions, list):
            continue
        for di in interactions:
            if not isinstance(di, dict):
                continue
            title = di.get("title") or ""
            severity = di.get("severity") or "OK"
            description = di.get("description") or ""
            key = (title, severity, description)
            entry = agg.setdefault(key, {"fire_count": 0, "last_seen_at": job.completed_at})
            entry["fire_count"] += 1
            if job.completed_at and (
                entry["last_seen_at"] is None or job.completed_at > entry["last_seen_at"]
            ):
                entry["last_seen_at"] = job.completed_at

    _min_dt = datetime.min.replace(tzinfo=timezone.utc)
    ordered = sorted(
        agg.items(),
        key=lambda kv: (kv[1]["fire_count"], kv[1]["last_seen_at"] or _min_dt),
        reverse=True,
    )[:200]

    return AiExtensionsResponse(
        items=[
            AiExtensionRow(
                drug_name=_drug_name_from_title(title),
                severity=severity,
                title=title,
                description=description,
                fire_count=entry["fire_count"],
                last_seen_at=entry["last_seen_at"].isoformat() if entry["last_seen_at"] else "",
            )
            for (title, severity, description), entry in ordered
        ]
    )
'@

if (-not $content.Contains($oldBlock)) {
  Write-Host "ERROR: the expected handler body was not found verbatim." -ForegroundColor Red
  Write-Host "The live code differs from what this fix expects. No changes made." -ForegroundColor Yellow
  Write-Host "Paste the current ai-extensions handler and the fix can be adjusted." -ForegroundColor Yellow
  exit 3
}
$content = $content.Replace($oldBlock, $newBlock)

# --- 3. Remove the now-unused `from sqlalchemy import text` import (avoid CI F401)
#     ONLY if text( is no longer used anywhere else in the file.
$remaining = ([regex]::Matches($content, 'text\(')).Count
if ($remaining -eq 0 -and $content.Contains("from sqlalchemy import text`n")) {
  $content = $content.Replace("from sqlalchemy import text`n", "")
  $removedImport = $true
} else {
  $removedImport = $false
}

# --- 4. Write back (UTF-8, no BOM, preserve LF) ---
$content = $content -replace "`r`n", "`n"
$utf8NoBom = New-Object System.Text.UTF8Encoding($false)
[System.IO.File]::WriteAllText((Resolve-Path $file), $content, $utf8NoBom)

Write-Host "Patched $file" -ForegroundColor Green
Write-Host "  + import PlanGenerationJob + datetime" -ForegroundColor Green
Write-Host "  + replaced JSONB SQL with decrypt-in-Python aggregation" -ForegroundColor Green
if ($removedImport) {
  Write-Host "  + removed now-unused 'from sqlalchemy import text' (keeps CI ruff green)" -ForegroundColor Green
} else {
  Write-Host "  note: kept 'from sqlalchemy import text' (still used by $remaining call(s))" -ForegroundColor DarkYellow
}
Write-Host ""
Write-Host "Next: git diff $file   then commit + push." -ForegroundColor Cyan
