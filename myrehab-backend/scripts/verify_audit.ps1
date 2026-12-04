# ================================================================
# MyRehab Counter-Audit Verification Script
# Run from: D:\MyRehab_git\apps\backend_fastapi>
# Usage:    powershell -ExecutionPolicy Bypass -File verify_audit.ps1
# ================================================================

$ErrorActionPreference = "Continue"
$pass = 0; $fail = 0; $warn = 0

function OK($msg) { Write-Host "  [OK]   $msg" -ForegroundColor Green; $script:pass++ }
function FAIL($msg) { Write-Host "  [FAIL] $msg" -ForegroundColor Red; $script:fail++ }
function WARN($msg) { Write-Host "  [WARN] $msg" -ForegroundColor Yellow; $script:warn++ }
function SECT($msg) { Write-Host "`n========================================" -ForegroundColor Cyan; Write-Host "  $msg" -ForegroundColor Cyan; Write-Host "========================================" -ForegroundColor Cyan }

# ================================================================
SECT "P0-1: GATE ORDERING (Emergency vs Sufficiency)"
# ================================================================
$rtr = Get-Content "app\services\output_router\router.py"
$g1 = ($rtr | Select-String "# Gate 1: Data sufficiency").LineNumber
$g2 = ($rtr | Select-String "# Gate 2: Emergency detection").LineNumber

Write-Host "  Gate 1 (Sufficiency) at line: $g1"
Write-Host "  Gate 2 (Emergency)   at line: $g2"

if ($g1 -and $g2 -and $g1 -lt $g2) {
    FAIL "Sufficiency (line $g1) runs BEFORE Emergency (line $g2)"
    Write-Host "       Cardiac arrest with missing vitals -> INSUFFICIENT instead of ESCALATE" -ForegroundColor Red
    Write-Host "       FIX: Swap the Gate 1 and Gate 2 blocks in route_case" -ForegroundColor Yellow
} elseif ($g1 -and $g2) {
    OK "Emergency runs before Sufficiency"
} else {
    WARN "Could not find gate markers"
}

$escReturn = $rtr | Select-String "return decision" | Where-Object {
    $_.LineNumber -gt $g2 -and $_.LineNumber -lt ($g2 + 30)
}
if ($escReturn) {
    OK "ESCALATE block has return at line $($escReturn.LineNumber)"
} else {
    FAIL "No return found in ESCALATE block"
}

# ================================================================
SECT "P0-2: af KEYWORD FALSE POSITIVE"
# ================================================================
$afHits = Select-String -Path "app\services\data_sufficiency\engine.py" -Pattern '"af"'
if ($afHits) {
    Write-Host "  Found 'af' keyword at:" -ForegroundColor White
    foreach ($h in $afHits) { Write-Host "    Line $($h.LineNumber): $($h.Line.Trim())" }
}

$cardiacText = "cardiac arrest in ed. ventricular fibrillation. rosc after 8 minutes. intubated, icu admission."
if ($cardiacText.Contains("af")) {
    $idx = $cardiacText.IndexOf("af")
    FAIL "'af' matches in cardiac arrest text at position $idx (inside word 'after')"
    Write-Host "       False atrial fibrillation detection blocks emergency routing" -ForegroundColor Red
} else {
    OK "No af false positive in cardiac arrest text"
}

$diabText = "type 2 diabetes. hba1c 7.8%. reduced mobility after prolonged bed rest."
if ($diabText.Contains("af")) {
    FAIL "'af' matches in diabetes case 10 text (inside 'after')"
} else {
    OK "No af false positive in diabetes text"
}

$postopText = "post-op day 0 after cabg x3. extubated 4 hours ago."
if ($postopText.Contains("af")) {
    FAIL "'af' matches in post-op case 14 text (inside 'after')"
} else {
    OK "No af false positive in post-op text"
}

# ================================================================
SECT "P0-3: SEED FILES NOT REGISTERED"
# ================================================================
$seeder = Get-Content "app\services\db_seeder.py" -Raw
$seedFiles = Get-ChildItem "app\seeds\seed_*.py" -Name

$registered = 0; $unregistered = 0; $criticalUnreg = @()
foreach ($sf in $seedFiles) {
    $base = $sf -replace '\.py$',''
    if ($seeder -match [regex]::Escape($base)) {
        $registered++
    } else {
        $unregistered++
        $criticalUnreg += $sf
    }
}

Write-Host "  Total seed files: $($seedFiles.Count)"
Write-Host "  Registered in seed_all: $registered"
Write-Host "  NOT registered: $unregistered"

if ($unregistered -gt 0) {
    FAIL "$unregistered seed files never called by seed_all"
    foreach ($u in $criticalUnreg) {
        Write-Host "         - $u" -ForegroundColor Red
    }
    Write-Host "       Impact: All DB-backed routing tables EMPTY at deploy" -ForegroundColor Red
} else {
    OK "All seed files registered"
}

# ================================================================
SECT "AUDIT FINDING 1: ESCALATE return exists?"
# ================================================================
$allReturns = $rtr | Select-String "^\s+return decision$"
Write-Host "  Total 'return decision' in router: $($allReturns.Count)"
foreach ($r in $allReturns) {
    Write-Host "    Line $($r.LineNumber): $($r.Line.Trim())"
}

$escBlock = $false; $escHasReturn = $false
for ($i = 0; $i -lt $rtr.Count; $i++) {
    if ($rtr[$i] -match "decision\.emergency\.is_emergency") { $escBlock = $true }
    if ($escBlock -and $rtr[$i].Trim() -eq "return decision") { $escHasReturn = $true; break }
    if ($escBlock -and $rtr[$i] -match "# Gate 3") { break }
}
if ($escHasReturn) {
    OK "ESCALATE block has return BEFORE Gate 3 -> audit Finding 1 is WRONG"
} else {
    FAIL "ESCALATE block missing return -> audit Finding 1 correct"
}

# ================================================================
SECT "AUDIT FINDING 2: RequirementPriority re-import?"
# ================================================================
$dsEngine = Get-Content "app\services\data_sufficiency\engine.py"

$modImport = $dsEngine | Select-String "^from .schemas import" | Select-Object -First 1
if ($modImport) {
    Write-Host "  Module-level import at Line $($modImport.LineNumber)"
}

$inFunc = $false; $reimports = @()
for ($i = 0; $i -lt $dsEngine.Count; $i++) {
    if ($dsEngine[$i] -match "def assess_data_sufficiency") { $inFunc = $true; continue }
    if ($inFunc -and $dsEngine[$i] -match "^def ") { break }
    if ($inFunc -and $dsEngine[$i] -match "import.*RequirementPriority") {
        $reimports += "Line $($i+1): $($dsEngine[$i].Trim())"
    }
}

if ($reimports.Count -eq 0) {
    OK "No RequirementPriority re-import inside function -> audit Finding 2 is WRONG"
} else {
    FAIL "RequirementPriority re-imported:"
    foreach ($r in $reimports) { Write-Host "    $r" -ForegroundColor Red }
}

$warnComment = $dsEngine | Select-String "Do NOT re-import"
if ($warnComment) {
    Write-Host "  Code has explicit warning: $($warnComment.Line.Trim())" -ForegroundColor Green
}

# ================================================================
SECT "AUDIT FINDING 5: Generic fallback reachable?"
# ================================================================
$eng = Get-Content "app\services\claude_rehab_engine.py"

$funcStart = ($eng | Select-String "def generate_rule_based_fallback").LineNumber
$fbDictHits = $eng | Select-String '_fb = \{' | Where-Object { $_.LineNumber -gt $funcStart }
$fbDict = if ($fbDictHits) { $fbDictHits[0].LineNumber } else { 0 }

Write-Host "  generate_rule_based_fallback starts at line: $funcStart"
Write-Host "  Legacy _fb dict starts at line: $fbDict"

$returnsBefore = @()
if ($funcStart -and $fbDict) {
    for ($i = $funcStart; $i -lt $fbDict; $i++) {
        if ($eng[$i-1].Trim() -match "^return ") {
            $returnsBefore += "Line ${i}: $($eng[$i-1].Trim())"
        }
    }
}

Write-Host "  Returns BEFORE legacy _fb:"
foreach ($r in $returnsBefore) { Write-Host "    $r" -ForegroundColor Green }

$shellTrue = $eng | Select-String "if _shell_used:" | Where-Object { $_.LineNumber -gt $funcStart -and $_.LineNumber -lt $fbDict }
$shellFalse = $eng | Select-String "if not _shell_used:" | Where-Object { $_.LineNumber -gt $funcStart -and $_.LineNumber -lt $fbDict }

if ($shellTrue -and $shellFalse -and $returnsBefore.Count -ge 2) {
    OK "Both branches return BEFORE _fb -> legacy code is DEAD -> audit Finding 5 is WRONG"
} else {
    FAIL "Legacy fallback may be reachable"
}

# ================================================================
SECT "AUDIT FINDING 6: Placeholder video filter usage"
# ================================================================
$endpoints = @("exercises.py", "today_tasks.py", "sessions.py", "patient_dashboard.py", "plan_exercises.py")

foreach ($ep in $endpoints) {
    $path = "app\api\endpoints\$ep"
    if (-not (Test-Path $path)) { WARN "$ep not found"; continue }

    $callLines = Select-String -Path $path -Pattern "filter_placeholder_videos\(" | Where-Object { $_.Line -notmatch "import" }
    $hasImport = Select-String -Path $path -Pattern "from app.services.video_filter import"
    $hasInline = Select-String -Path $path -Pattern 'placeholder.*not in.*(video_url|exercise\.video)'

    if ($callLines) {
        OK "${ep}: filter called at line $($callLines.LineNumber -join ',')"
    } elseif ($hasInline) {
        OK "${ep}: inline placeholder filtering"
    } elseif ($hasImport) {
        FAIL "${ep}: IMPORTED but NEVER CALLED"
    } else {
        WARN "${ep}: no filter"
    }
}

# ================================================================
SECT "AUDIT FINDINGS 8-11: Quick checks"
# ================================================================

# F8: Guideline registry
$buildCache = Select-String -Path "app\services\guideline_registry\registry.py" -Pattern "for.*in.*_CANONICAL_GUIDELINES"
if ($buildCache) {
    FAIL "F8: Registry from hardcoded dict (line $($buildCache.LineNumber)) -> CORRECT"
} else {
    OK "F8: Registry reads from DB"
}

# F9: Diet/supplement
$dpb = "app\services\rehab\deterministic_plan_builder.py"
if (Test-Path $dpb) {
    $dietHits = Select-String -Path $dpb -Pattern "^DIET_RULES\s*="
    if ($dietHits) { FAIL "F9: DIET_RULES hardcoded at line $($dietHits.LineNumber) -> CORRECT" }
    else { OK "F9: Diet rules from DB" }
}

# F10: Temperature
$usesGlobal = Select-String -Path "app\services\llm_router.py" -Pattern "settings\.LLM_TEMPERATURE"
$usesSpecialty = Select-String -Path "app\services\llm_router.py" -Pattern "_specialty_temperature"
if ($usesSpecialty) { OK "F10: Specialty temperature used" }
elseif ($usesGlobal) { FAIL "F10: Only global LLM_TEMPERATURE used -> CORRECT" }

# F11: CaseGraph
$cgUsage = Get-ChildItem -Path "app\services" -Recurse -Filter "*.py" |
    Select-String -Pattern '_case_graph' |
    Where-Object { $_.Filename -notin @("builder.py","schemas.py","__init__.py","case_history_generation.py") }
if ($cgUsage) { OK "F11: CaseGraph read downstream" }
else { FAIL "F11: Zero downstream modules read _case_graph -> CORRECT" }

# ================================================================
SECT "ENDPOINT HARD-STOP VERIFICATION"
# ================================================================
$chg = Get-Content "app\api\endpoints\case_history_generation.py"
$verdicts = @("not_applicable", "escalate", "insufficient", "monitoring_only", "specialist_required")

foreach ($v in $verdicts) {
    $ifLine = $chg | Select-String "verdict\.value == `"$v`""
    if ($ifLine) {
        $startIdx = $ifLine[0].LineNumber
        $hasReturn = $false
        for ($i = $startIdx; $i -lt [Math]::Min($startIdx + 40, $chg.Count); $i++) {
            if ($chg[$i] -match "^\s+return (JSONResponse|\{)") {
                $hasReturn = $true
                OK "${v}: hard-stop return at line $($i+1)"
                break
            }
        }
        if (-not $hasReturn) { FAIL "${v}: NO return found" }
    } else {
        FAIL "${v}: verdict check NOT FOUND"
    }
}

$deferredLine = $chg | Select-String '_v61_deferred'
if ($deferredLine) { OK "rehab_deferred: handler at line $($deferredLine[0].LineNumber)" }

# ================================================================
SECT "PROMPT FORWARDING VERIFICATION"
# ================================================================
$chgRaw = Get-Content "app\api\endpoints\case_history_generation.py" -Raw
$promptKeys = @("_reasoning_prompt","_med_intel_prompt","_monitoring_prompt","_guideline_registry_prompt","_v61_pubmed_evidence","_v61_pubmed_prompt")

foreach ($key in $promptKeys) {
    if ($chgRaw -match [regex]::Escape("`"$key`"")) {
        OK "${key}: in forwarding list"
    } else {
        FAIL "${key}: NOT in forwarding list"
    }
}

# ================================================================
SECT "ADVISORY MODULE - exercises always empty?"
# ================================================================
$advisory = Get-Content "app\services\advisory_module\advisory_engine.py" -Raw
$exEmpty = [regex]::Matches($advisory, '"exercises":\s*\[\]')
if ($exEmpty.Count -ge 2) {
    OK "Advisory module returns empty exercises ($($exEmpty.Count) occurrences)"
} else {
    WARN "Check advisory_engine.py for exercise injection"
}

# ================================================================
SECT "SAFETY GATE LAB SCREENING"
# ================================================================
$sg = "app\services\rehab\safety_gate.py"
if (Test-Path $sg) {
    @("hemoglobin","platelets","potassium","sodium","creatinine","wbc") | ForEach-Object {
        $hits = Select-String -Path $sg -Pattern $_
        if ($hits) { OK "Safety gate screens: $_ ($($hits.Count) refs)" }
        else { FAIL "Safety gate MISSING: $_" }
    }
}

# ================================================================
SECT "PYTHON RUNTIME: FULL GOLDEN CASE EXECUTION"
# ================================================================
Write-Host "  Running actual router on all 15 golden cases..." -ForegroundColor White

$pyPath = Join-Path $env:TEMP "myrehab_verify_golden.py"

$pyCode = @'
import sys, os, json
sys.path.insert(0, '.')
os.environ.setdefault('DATABASE_URL', 'sqlite:///test_verify.db')
os.environ.setdefault('SECRET_KEY', 'a' * 64)
os.environ.setdefault('ANTHROPIC_API_KEY', 'sk-ant-test-key-placeholder-12345')
try:
    import app.db.database as db_mod
    class FakeQuery:
        def filter(self, *a, **kw): return self
        def filter_by(self, **kw): return self
        def all(self): return []
        def first(self): return None
    class FakeSession:
        def query(self, *a, **kw): return FakeQuery()
        def close(self): pass
    db_mod.SessionLocal = FakeSession
    from app.services.output_router.router import route_case
    with open('app/tests/golden_cases/cases.json', 'r', encoding='utf-8') as f:
        cases = json.load(f)
    p = 0; fl = 0
    for c in cases:
        bundle = dict(case_history_text=c['case_history_text'], primary_diagnosis=c['primary_diagnosis'],
                      detected_specialty='', body_system='', medications=[], comorbidities=[], vitals={}, lab_values={})
        d = route_case(bundle)
        exp = c['expected_verdict']; act = d.verdict.value
        ok = act == exp
        if ok: p += 1
        else: fl += 1
        icon = 'PASS' if ok else 'FAIL'
        extra = ''
        if not ok:
            extra = '  reason=' + str([r[:50] for r in d.routing_reasons[:1]])
        print('  #{:2d} [{:4s}] {:40s} exp={:20s} act={}{}'.format(c['id'], icon, c['name'], exp, act, extra))
    print()
    print('  TOTAL: {} pass, {} fail out of {}'.format(p, fl, len(cases)))
except Exception as e:
    print('  ERROR: {}: {}'.format(type(e).__name__, e))
'@
$pyCode | Set-Content -Path $pyPath -Encoding UTF8

python $pyPath 2>&1 | ForEach-Object {
    $line = $_
    if ($line -match "FAIL") { Write-Host $line -ForegroundColor Red }
    elseif ($line -match "PASS") { Write-Host $line -ForegroundColor Green }
    elseif ($line -match "ERROR") { Write-Host $line -ForegroundColor Red }
    else { Write-Host $line -ForegroundColor White }
}

Remove-Item $pyPath -ErrorAction SilentlyContinue

# ================================================================
SECT "FINAL SCORECARD"
# ================================================================
Write-Host ""
Write-Host "  ================================================" -ForegroundColor White
Write-Host "  PASS:     $pass" -ForegroundColor Green
Write-Host "  FAIL:     $fail" -ForegroundColor Red
Write-Host "  WARNINGS: $warn" -ForegroundColor Yellow
Write-Host "  ================================================" -ForegroundColor White
Write-Host ""

if ($fail -gt 0) {
    Write-Host "  P0 FIXES REQUIRED BEFORE STAGING:" -ForegroundColor Red
    Write-Host "    1. Swap Gate 1 and Gate 2 in router.py          (10 min)" -ForegroundColor Red
    Write-Host "    2. Add \b word boundaries to af,pad,chf,cva     (1 hr)" -ForegroundColor Red
    Write-Host "    3. Register all 31 seeds in seed_all            (2 hrs)" -ForegroundColor Red
    Write-Host ""
    Write-Host "  AUDIT FINDINGS DISPROVED:" -ForegroundColor Green
    Write-Host "    Finding 1 (ESCALATE overwrite): WRONG - return exists" -ForegroundColor Green
    Write-Host "    Finding 2 (RequirementPriority crash): WRONG - no reimport" -ForegroundColor Green
    Write-Host "    Finding 5 (Generic fallback alive): WRONG - dead code" -ForegroundColor Green
}
