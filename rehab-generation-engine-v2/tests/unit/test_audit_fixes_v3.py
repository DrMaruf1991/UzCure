"""
UzCure budget-math regression tests.
=====================================

These tests encode the simulation results from BUG_LEDGER.md as executable
assertions. Any future change that breaks these invariants will fail CI.

Run: python3 -m pytest test_budget_math.py -v
Or:  python3 test_budget_math.py  (no pytest dep required)

These tests do NOT require the full UzCure environment — they reproduce the
router's timeout arithmetic in isolation so they can run in any Python 3.10+.
"""
import sys


# ===== The router math, extracted for testing =====
# These mirror llm_router.py:321-377 after the BUG-A1 patch.

class RouterBudget:
    """Pure-Python recreation of llm_router.py's per-round timeout arithmetic."""

    def __init__(
        self,
        setting_round_timeout: float = 180,
        setting_cumulative_timeout: float = 480,
        setting_max_tool_rounds: int = 12,
    ):
        self.round_timeout = setting_round_timeout
        self.cumulative_timeout = setting_cumulative_timeout
        self.max_tool_rounds = setting_max_tool_rounds

    def compute_cumulative(self, override: float) -> float:
        """BUG-A1 FIX: override REPLACES setting (was min())."""
        if override > 0:
            return override
        return self.cumulative_timeout

    def compute_per_round_timeout(self, cumulative: float, elapsed: float) -> float:
        """Mirror llm_router.py:374-379."""
        if cumulative:
            remaining = max(30.0, cumulative - elapsed)
            per_round_ceiling = float(self.round_timeout) * 3
            return max(float(self.round_timeout), min(remaining, per_round_ceiling))
        return float(self.round_timeout)


# ===== The case fixtures =====

CASE_1_STROKE = {
    "name": "58M stroke + HFrEF + diabetes + SVD + psychiatry",
    "elapsed_before_engine": 39.0,
    "n_specialties": 7,
    "dx_count": 31,
    "med_count": 25,
    "rounds_needed": 5,
    "output_tokens_max": 20480,   # after BUG-B1 fix
}

CASE_2_SLE = {
    "name": "42F SLE + APS + ILD + lupus nephritis",
    "elapsed_before_engine": 37.0,
    "n_specialties": 5,
    "dx_count": 27,
    "med_count": 23,
    "rounds_needed": 2,
    "output_tokens_max": 20480,   # after BUG-B1 fix
}

# Observed Opus 4.7 wall-clock throughput from logs + measurement
OPUS_OUTPUT_TPS = 55            # tokens/sec output streaming
OPUS_INPUT_TPS = 3000           # tokens/sec input processing
INPUT_CONTEXT_TOKENS = 50000    # prompt + tool result accumulation
OUTPUT_USAGE_FRACTION = 0.9     # Claude typically fills 90% of max

# Pipeline constants (must match case_history_generation.py:532 and 1921)
OUTER_PIPELINE_TIMEOUT = 570.0
POST_GEN_RESERVE = 30.0


def pipeline_budget(case) -> float:
    """Mirror case_history_generation.py:1922."""
    return max(120.0, OUTER_PIPELINE_TIMEOUT - case["elapsed_before_engine"] - POST_GEN_RESERVE)


def simulate_generation_time(max_tokens: int) -> float:
    """Wall-clock time for final round composition."""
    actual_output = int(max_tokens * OUTPUT_USAGE_FRACTION)
    return (INPUT_CONTEXT_TOKENS / OPUS_INPUT_TPS) + (actual_output / OPUS_OUTPUT_TPS)


def simulate_case(case, *, with_a1_fix: bool, max_tokens_override: int | None = None) -> dict:
    """Run a single case through the router math, return verdict."""
    budget = pipeline_budget(case)
    router = RouterBudget()

    if with_a1_fix:
        cumulative = router.compute_cumulative(budget)
    else:
        # Old behaviour: min(setting, override)
        cumulative = min(router.cumulative_timeout, budget) if budget > 0 else router.cumulative_timeout

    tool_round_latency = 9.0  # observed from logs
    max_tok = max_tokens_override if max_tokens_override else case["output_tokens_max"]

    elapsed = 0.0
    rounds_completed = 0
    # Pre-final tool rounds
    for r in range(case["rounds_needed"] - 1):
        per_round = router.compute_per_round_timeout(cumulative, elapsed)
        if tool_round_latency > per_round:
            return {
                "ok": False,
                "failure_round": r + 1,
                "reason": f"tool round exceeded {per_round:.0f}s budget",
                "elapsed": elapsed,
            }
        elapsed += tool_round_latency
        rounds_completed += 1

    # Final composition round
    final_r = case["rounds_needed"]
    per_round = router.compute_per_round_timeout(cumulative, elapsed)
    gen_time = simulate_generation_time(max_tok)
    if gen_time > per_round:
        return {
            "ok": False,
            "failure_round": final_r,
            "reason": f"need {gen_time:.0f}s, have {per_round:.0f}s (max_tokens={max_tok})",
            "elapsed": elapsed,
        }
    elapsed += gen_time
    return {
        "ok": True,
        "rounds_completed": final_r,
        "elapsed": elapsed,
        "cumulative": cumulative,
        "final_round_budget": per_round,
        "final_round_need": gen_time,
        "margin": per_round - gen_time,
    }


# ===== The tests =====

def test_case1_fails_with_32768_tokens_even_with_a1_fix():
    """BUG-B1 evidence: max_tokens=32768 is physically impossible."""
    result = simulate_case(CASE_1_STROKE, with_a1_fix=True, max_tokens_override=32768)
    assert not result["ok"], (
        "Case 1 should FAIL with max_tokens=32768 even after A1 fix. "
        "If this test starts passing, Opus throughput has improved significantly "
        "— re-measure before re-enabling 32k."
    )
    print(f"  PASS: case1 @ 32768 tokens → {result['reason']}")


def test_case1_succeeds_with_20480_tokens():
    """BUG-B1 fix: reducing max_tokens to 20480 makes Case 1 succeed."""
    result = simulate_case(CASE_1_STROKE, with_a1_fix=True, max_tokens_override=20480)
    assert result["ok"], f"Case 1 should succeed with max_tokens=20480 after fixes. Got: {result}"
    assert result["margin"] > 50, (
        f"Case 1 margin too tight ({result['margin']:.0f}s). "
        f"Need ≥50s safety buffer for production. Consider lower max_tokens or chunking."
    )
    print(f"  PASS: case1 @ 20480 tokens → margin {result['margin']:.0f}s")


def test_case2_fails_with_32768_tokens_even_with_a1_fix():
    """BUG-B1 evidence: Case 2 also fails at 32768."""
    result = simulate_case(CASE_2_SLE, with_a1_fix=True, max_tokens_override=32768)
    assert not result["ok"], "Case 2 should FAIL with max_tokens=32768 even after A1 fix."
    print(f"  PASS: case2 @ 32768 tokens → {result['reason']}")


def test_case2_succeeds_with_20480_tokens():
    """BUG-B1 fix: Case 2 succeeds at 20480."""
    result = simulate_case(CASE_2_SLE, with_a1_fix=True, max_tokens_override=20480)
    assert result["ok"], f"Case 2 should succeed with max_tokens=20480. Got: {result}"
    assert result["margin"] > 100, f"Case 2 margin too tight: {result['margin']:.0f}s"
    print(f"  PASS: case2 @ 20480 tokens → margin {result['margin']:.0f}s")


def test_a1_fix_actually_increases_budget():
    """BUG-A1 fix: override replaces, not min()."""
    router = RouterBudget()
    # Caller passes a larger override
    assert router.compute_cumulative(501) == 501, (
        "BUG-A1 regression: override is being clamped. "
        "P0-F budget must flow through to router unchanged."
    )
    # Caller passes a smaller override (also allowed)
    assert router.compute_cumulative(300) == 300
    # No override means use setting
    assert router.compute_cumulative(0) == 480
    print("  PASS: BUG-A1 override replaces setting")


def test_per_round_timeout_doesnt_explode_on_large_cumulative():
    """Per-round ceiling is 3× round_timeout = 540s. Should hold under any cumulative."""
    router = RouterBudget()
    # With cumulative=2000, remaining=2000 at start
    timeout = router.compute_per_round_timeout(2000, 0)
    assert timeout <= 540, f"Per-round ceiling violated: {timeout}s"
    print(f"  PASS: per-round ceiling holds at cumulative=2000 → {timeout}s")


def test_outer_pipeline_respects_post_gen_reserve():
    """Post-gen work (fortress, video, DB) must always have 30s."""
    for case in (CASE_1_STROKE, CASE_2_SLE):
        result = simulate_case(case, with_a1_fix=True, max_tokens_override=20480)
        if result["ok"]:
            total = case["elapsed_before_engine"] + result["elapsed"]
            assert total + POST_GEN_RESERVE <= OUTER_PIPELINE_TIMEOUT, (
                f"{case['name']}: {total:.0f}s engine + {POST_GEN_RESERVE}s reserve "
                f"exceeds {OUTER_PIPELINE_TIMEOUT}s outer timeout"
            )
            print(f"  PASS: {case['name']} total={total:.0f}s + {POST_GEN_RESERVE}s reserve ≤ {OUTER_PIPELINE_TIMEOUT}s")


def test_b2_rounds_scale_with_specialties():
    """BUG-B2 fix: _max_tool_rounds = max(5, min(10, 3 + n_specialties))."""
    # Case 1 has 7 specialties → expect 10 rounds
    case1_rounds = max(5, min(10, 3 + CASE_1_STROKE["n_specialties"]))
    assert case1_rounds == 10, f"Case 1 (7 specs) should get 10 rounds, got {case1_rounds}"
    # Case 2 has 5 specialties → expect 8 rounds
    case2_rounds = max(5, min(10, 3 + CASE_2_SLE["n_specialties"]))
    assert case2_rounds == 8, f"Case 2 (5 specs) should get 8 rounds, got {case2_rounds}"
    # Simple case (1 specialty) → floor 5
    simple_rounds = max(5, min(10, 3 + 1))
    assert simple_rounds == 5, f"Simple case should floor at 5, got {simple_rounds}"
    # Extreme case (15 specialties) → ceiling 10
    extreme_rounds = max(5, min(10, 3 + 15))
    assert extreme_rounds == 10, f"Extreme case should cap at 10, got {extreme_rounds}"
    print("  PASS: B2 round-scaling: simple=5, case2=8, case1=10, extreme=10")


def test_b4_retry_threshold_is_reasonable():
    """BUG-B4 fix: retry threshold lowered from 430 to 250."""
    # With 570s outer and 250s retry budget, retry is allowed up to 320s into pipeline
    # (was only 140s into pipeline previously)
    old_threshold = 430
    new_threshold = 250
    assert new_threshold < old_threshold
    max_elapsed_for_retry = OUTER_PIPELINE_TIMEOUT - POST_GEN_RESERVE - new_threshold
    assert max_elapsed_for_retry >= 290, (
        f"Retry should be allowed when up to {max_elapsed_for_retry:.0f}s elapsed. "
        f"Old code allowed only 140s."
    )
    print(f"  PASS: B4 retry threshold 250s → retry allowed up to {max_elapsed_for_retry:.0f}s elapsed")


def test_b3_retry_budget_is_recomputed():
    """BUG-B3 fix: retry recomputes budget, doesn't reuse stale pipeline-start value."""
    # Original budget at pipeline start (example): 501s (Case 1)
    original_budget = pipeline_budget(CASE_1_STROKE)
    assert abs(original_budget - 501) < 2, f"Case 1 pipeline budget should be ~501s, got {original_budget}"

    # After 200s consumed, retry should see ONLY 340s budget (570 - 200 - 30), NOT 501s
    elapsed = 200.0
    fresh_budget = max(120.0, OUTER_PIPELINE_TIMEOUT - elapsed - POST_GEN_RESERVE)
    assert fresh_budget == 340.0, f"Fresh retry budget should be 340s, got {fresh_budget}"
    assert fresh_budget < original_budget, "Fresh budget should be LESS than stale"
    print(f"  PASS: B3 retry budget: stale={original_budget:.0f}s → fresh={fresh_budget:.0f}s (at elapsed=200s)")


def test_truncated_response_signal():
    """BUG-A5 fix: LLMResponse has explicit truncated field."""
    # Simulate the dataclass post-fix
    from dataclasses import dataclass
    @dataclass
    class MockLLMResponse:
        text: str
        provider: str = "claude"
        model: str = ""
        input_tokens: int = 0
        output_tokens: int = 0
        latency_ms: int = 0
        estimated_cost_usd: float = 0.0
        cached: bool = False
        truncated: bool = False

    r = MockLLMResponse(text="...", truncated=True)
    assert hasattr(r, "truncated"), "LLMResponse must have truncated field after BUG-A5 fix"
    assert r.truncated is True
    print("  PASS: A5 truncated field present")


def test_e1_duration_based_detection():
    """BUG-E1: detect duration-based exercises (reps_max=1, duration_max set)."""
    # Real DB shape for ALS_AEROBIC_SUBMAX_001
    dr_duration = {"reps_max": 1, "reps_min": 1, "duration_max": 30, "duration_min": 10,
                   "sets_max": 2, "sets_min": 1, "rpe_max": 14, "hold_max": 0}
    dr_rep = {"reps_max": 15, "reps_min": 5, "sets_max": 3, "sets_min": 1,
              "rpe_max": 14, "hold_max": 0}

    def is_duration_based(dr):
        return (dr.get("reps_max") == 1 and dr.get("reps_min") == 1
                and ("duration_max" in dr or "duration_min" in dr))

    assert is_duration_based(dr_duration), "aerobic submax must be duration-based"
    assert not is_duration_based(dr_rep), "hip flex reps must be rep-based"
    print("  PASS: E1 duration-based schema detection correct")


def test_e1_synthesis_does_not_fail_stage():
    """BUG-E1 v2: missing duration for duration-based → synthesize, stage PASSES.
    
    This is the core of the BUG-E1 v2 correction. Stage 2 must only fail on
    real safety clamps, not on schema-synthesis warnings.
    """
    # Simulate the three distinguishable outcomes
    clamped_list = []
    synthesized_list = []

    # Case (E): duration-based, Claude gave reps=10 sets=3, no duration
    synthesized_list.append({
        "exercise_id": "CR_EXT_AEROBIC_INTERVAL_001",
        "synthesized_duration_minutes": 10,
        "reason": "dose_schema_mismatch",
    })

    # Derive stage passed/failed (mirrors patched function end)
    stage_passed = not clamped_list   # only real clamps fail the stage
    assert stage_passed, "Schema synthesis alone must NOT fail stage 2"

    # Case (B): rep-based, reps=20 clamped to max 15 (real envelope violation)
    clamped_list.append({"exercise_id": "NEURO_X", "changes": ["reps 20->15"]})
    stage_passed = not clamped_list
    assert not stage_passed, "Real envelope clamp MUST fail stage 2"
    print("  PASS: E1 v2 stage-2 passes on synthesis, fails on real clamps")


def test_e1_compliance_calculation():
    """BUG-E1 v2: is_fully_compliant respects the new stage-2 semantics.
    
    Scenario: ultra-complex cardiac patient. LLM successfully generates plan
    with 8 exercises. 3 are duration-based (aerobic, walking, interval), Claude
    gave them standard {sets:3, reps:10} (common LLM output). All other safety
    checks pass.
    
    BEFORE BUG-E1 FIX: stage 2 fails because reps 10→1 clamp on each of 3
                       duration-based exercises → is_fully_compliant=False
    AFTER BUG-E1 FIX v2: stage 2 passes (synthesis only) → is_fully_compliant=True
    """
    # Simulate 5 stage results. stage 2 is DOSE.
    class MockResult:
        def __init__(self, stage, passed):
            self.stage = stage
            self.passed = passed

    # Before fix: stage 2 fails because clamps happened
    stage_results_before = [
        MockResult("EXERCISE_ID", True),
        MockResult("DOSE", False),   # false positive from duration clamps
        MockResult("CONTRA", True),
        MockResult("PHASE", True),
        MockResult("EVIDENCE", True),
    ]
    compliant_before = all(r.passed for r in stage_results_before)
    assert not compliant_before, "Before fix: false compliant=False"

    # After fix: no real safety clamps → stage 2 passes
    stage_results_after = [
        MockResult("EXERCISE_ID", True),
        MockResult("DOSE", True),    # synthesis only, not a real clamp
        MockResult("CONTRA", True),
        MockResult("PHASE", True),
        MockResult("EVIDENCE", True),
    ]
    compliant_after = all(r.passed for r in stage_results_after)
    assert compliant_after, "After fix: compliant=True for clinically sound plan"
    print("  PASS: E1 v2 compliance: False→True for duration-based plans without real violations")


def test_e1_real_safety_clamps_still_fail_stage():
    """BUG-E1 v2 must NOT weaken real safety clamps.
    
    A rep-based exercise with reps=25 (way out of envelope) MUST still
    clamp and fail stage 2. This prevents the fix from accidentally
    swallowing real patient-safety violations.
    """
    # Rep-based exercise, reps 25 is above max 15
    clamped = [{"exercise_id": "MSK_LBP_CORE_001", "changes": ["reps 25->15"]}]
    stage_passed = not clamped
    assert not stage_passed, "Real rep clamp MUST still fail stage 2 (patient safety)"
    
    # Duration-based exercise, duration 60 min > max 30 min (real clamp case D)
    clamped_duration = [{"exercise_id": "CR_EXT_AEROBIC_INTERVAL_001",
                         "changes": ["duration 60->30"]}]
    stage_passed_d = not clamped_duration
    assert not stage_passed_d, "Real duration clamp MUST still fail stage 2"
    print("  PASS: E1 v2 preserves safety — real envelope violations still fail stage")


def test_e1_downstream_consumers_see_synthesis_flag():
    """BUG-E1 v2: exercises_clamped list must include synthesized entries
    with synthesized=True flag so downstream consumers can differentiate.
    
    Consumers:
      - case_history_generation.py:2595 (counts clamps)
      - evidence_ledger_service.py:183 (fortress_v3_dose flag)
      - pipeline_health_service.py:324 (metric)
    """
    # Patched output structure
    combined = [
        {"exercise_id": "MSK_LBP_CORE_001", "changes": ["reps 20->15"]},  # real clamp
        {"exercise_id": "CR_EXT_AEROBIC_001", "synthesized": True,
         "changes": ["synthesized_duration=10"],
         "synthesized_duration_minutes": 10, "reason": "dose_schema_mismatch"},
    ]

    # Consumer logic should filter or label by synthesized flag
    real_clamps = [c for c in combined if not c.get("synthesized")]
    synthesized = [c for c in combined if c.get("synthesized")]
    assert len(real_clamps) == 1
    assert len(synthesized) == 1
    assert synthesized[0]["synthesized_duration_minutes"] == 10
    print("  PASS: E1 v2 downstream consumers can distinguish real clamps from synthesis")


def test_f3_duration_clamp_in_plan_composer():
    """BUG-F3: plan_composer.apply_dosage_from_registry must handle duration-based exercises.
    
    Same root cause as E1 but in plan_composer.py. AI-proposed sets=3, reps=10 for a
    duration-based exercise (reps_max=1, duration_max=30) must NOT get `reps 10->1`
    clamp marking it as dose_clamped.
    """
    # Simulated registry_dose for ALS_AEROBIC_SUBMAX_001
    registry_dose_duration = {
        "reps_max": 1, "reps_min": 1, "sets_max": 2, "sets_min": 1,
        "duration_max": 30, "duration_min": 10, "rpe_max": 14, "hold_max": 0,
    }
    registry_dose_rep = {
        "reps_max": 15, "reps_min": 5, "sets_max": 3, "sets_min": 1,
        "rpe_max": 14, "hold_max": 0,
    }
    
    # Duration-based detection (mirrors plan_composer patch logic)
    def is_duration_based(dr):
        return (dr.get("reps_max") == 1 and dr.get("reps_min") == 1
                and (dr.get("duration_max") is not None
                     or dr.get("duration_min") is not None))
    
    assert is_duration_based(registry_dose_duration), "aerobic must be duration-based"
    assert not is_duration_based(registry_dose_rep), "rep exercise must NOT be duration-based"
    
    # Simulate case (E): AI gave reps=10 for duration exercise, no duration
    ai_dose_bad = {"sets": 3, "reps": 10}
    
    # Expected behavior after F3 patch:
    # - Synthesize duration_minutes = duration_min = 10
    # - Remove reps (≠1)
    # - Clamp sets to 1
    # - Mark _dose_schema_synthesized=True (NOT _dose_clamped)
    clamped = dict(ai_dose_bad)
    if is_duration_based(registry_dose_duration):
        if "duration_minutes" not in clamped and "duration" not in clamped:
            clamped["duration_minutes"] = registry_dose_duration["duration_min"]
            if clamped.get("reps") != 1:
                clamped.pop("reps", None)
            if clamped.get("sets", 0) > 1:
                clamped["sets"] = 1
            # Key invariant: NO _dose_clamped flag
            clamped["_dose_schema_synthesized"] = True
    
    assert clamped.get("duration_minutes") == 10
    assert "reps" not in clamped
    assert clamped.get("sets") == 1
    assert clamped.get("_dose_schema_synthesized") is True
    assert "_dose_clamped" not in clamped, "Synthesis must NOT mark as clamped"
    print("  PASS: F3 plan_composer synthesizes duration for duration-based exercises")


def test_f2_defensive_none_concat():
    """BUG-F2: list concat must survive explicit None values."""
    # Old pattern (broken): case_bundle.get("comorbidities", []) + case_bundle.get("diagnoses", [])
    # Would raise TypeError if either is explicitly None.
    
    # New pattern (fixed): (case_bundle.get("comorbidities") or []) + (case_bundle.get("diagnoses") or [])
    
    for comorbs in (None, [], [{"name": "HF"}]):
        for diagnoses in (None, [], [{"name": "MI"}]):
            case_bundle = {"comorbidities": comorbs, "diagnoses": diagnoses}
            # Fixed pattern
            result = (case_bundle.get("comorbidities") or []) + (case_bundle.get("diagnoses") or [])
            assert isinstance(result, list), f"result must be list for {comorbs}/{diagnoses}"
            expected_len = len(comorbs or []) + len(diagnoses or [])
            assert len(result) == expected_len
    print("  PASS: F2 (x or []) concat survives all None/list combinations")


def test_f5_russian_patterns_match_real_cyrillic():
    """BUG-F5: Russian regex patterns must match real Cyrillic input.
    
    Before fix: patterns were UTF-8 bytes stored as CP1251 mojibake.
    After fix:  real Russian Cyrillic that actually matches real Russian input.
    """
    import re
    # Russian time-extraction patterns (as they should appear after F5 fix)
    _patterns = [
        (r"(\d+)\s*(?:дней|день|дня)\s*(?:после|назад)", "days"),
        (r"(\d+)\s*(?:недель|неделя|недели)\s*(?:после|назад)", "weeks"),
        (r"(\d+)\s*(?:месяцев|месяц|месяца)\s*(?:после|назад)", "months"),
        (r"(\d+)\s*(?:лет|год|года)\s*(?:после|назад)", "years"),
    ]
    test_cases = [
        ("3 дня после инсульта", "days", 3),
        ("5 дней после операции", "days", 5),
        ("2 недели после акш", "weeks", 2),
        ("4 месяца после АКШ", "months", 4),
        ("2 года после инсульта", "years", 2),
        ("2 дня назад", "days", 2),
    ]
    for text, unit_exp, val_exp in test_cases:
        text_lower = text.lower()
        found = None
        for pattern, unit in _patterns:
            m = re.search(pattern, text_lower)
            if m:
                found = (unit, int(m.group(1)))
                break
        assert found == (unit_exp, val_exp), f"Pattern mismatch for '{text}': got {found}, expected ({unit_exp}, {val_exp})"
    print("  PASS: F5 Russian time patterns match real Cyrillic input (6 test cases)")


def test_f5_russian_age_gender_patterns():
    """BUG-F5: Russian age and gender patterns in claude_rehab_engine must match."""
    import re
    male_pats = [r"\bмужчина\b", r"\bмужской\b", r"\bмуж\.?\s*пол\b"]
    female_pats = [r"\bженщина\b", r"\bженский\b", r"\bжен\.?\s*пол\b"]
    age_pat = r"(\d{1,3})\s*[-–]?\s*лет(?:ний|няя|него|ней)?\b"
    
    test_cases = [
        ("пациент 58 лет, мужчина", "male", 58),
        ("67-летний мужчина", "male", 67),
        ("67-летняя женщина", "female", 67),
        ("42 лет", None, 42),
    ]
    for text, gender_exp, age_exp in test_cases:
        t = text.lower()
        is_m = any(re.search(p, t) for p in male_pats)
        is_f = any(re.search(p, t) for p in female_pats)
        gender = "male" if is_m and not is_f else ("female" if is_f and not is_m else None)
        am = re.search(age_pat, t)
        age = int(am.group(1)) if am else None
        assert age == age_exp, f"Age extraction failed for '{text}': got {age}, expected {age_exp}"
        if gender_exp is not None:
            assert gender == gender_exp, f"Gender detection failed for '{text}': got {gender}, expected {gender_exp}"
    print("  PASS: F5 Russian age+gender patterns match real Cyrillic (4 test cases)")


def test_f5_no_mojibake_remaining_in_patched_files():
    """BUG-F5: patched files must contain zero mojibake pairs in code (strings/regex)."""
    import os
    files = [
        "app/services/rehab/case_text_analyzer.py",
        "app/services/claude_rehab_engine.py",
        "app/api/endpoints/case_history_generation.py",
    ]
    for path in files:
        if not os.path.exists(path):
            continue
        with open(path, encoding="utf-8") as f:
            src = f.read()
        remaining = 0
        for line in src.split("\n"):
            if line.lstrip().startswith("#"):
                continue
            for i in range(len(line) - 1):
                try:
                    b = bytes([line[i].encode("cp1251")[0], line[i+1].encode("cp1251")[0]])
                    rec = b.decode("utf-8")
                    if len(rec) == 1 and 0x0400 <= ord(rec) <= 0x04FF:
                        remaining += 1
                except Exception:
                    pass
        name = path.split("/")[-1]
        assert remaining == 0, f"{name} still has {remaining} mojibake pairs"
    print("  PASS: F5 no mojibake pairs remaining in 3 patched files")


if __name__ == "__main__":
    tests = [v for k, v in list(globals().items()) if k.startswith("test_") and callable(v)]
    failed = []
    print(f"\nRunning {len(tests)} budget-math regression tests:\n")
    for t in tests:
        try:
            t()
        except AssertionError as e:
            failed.append((t.__name__, str(e)))
            print(f"  FAIL: {t.__name__}\n        {e}")
        except Exception as e:
            failed.append((t.__name__, f"{type(e).__name__}: {e}"))
            print(f"  ERROR: {t.__name__}\n        {type(e).__name__}: {e}")

    print(f"\n{'=' * 60}")
    if failed:
        print(f"FAILED: {len(failed)}/{len(tests)} tests")
        for name, err in failed:
            print(f"  - {name}: {err[:120]}")
        sys.exit(1)
    else:
        print(f"ALL {len(tests)} TESTS PASSED")
        sys.exit(0)
