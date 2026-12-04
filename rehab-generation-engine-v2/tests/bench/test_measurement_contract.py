"""What the contract measurement asserts, so a regression breaks a test not a table.

A measurement runner that prints a number nobody checks is a report, not an
instrument. Everything the printed table claims as MEASURED is asserted here on
the same code path the runner uses, plus two guards that have nothing to do with
the numbers: that the extended corpus is deterministic, and that adding six
shapes did not change what `compare.py` and `corpus_sweep.py` mean by "the
corpus".
"""

from __future__ import annotations

from dataclasses import replace

import pytest

import tests.bench.env  # noqa: F401  — imported for its import-time environment

from app.features.plan_generation.infrastructure.openai_provider import _OPENAI_PRICING
from tests.bench import corpus as base_corpus
from tests.bench import corpus_extended as cx
from tests.bench import measurement as m


# ── the existing bench must keep meaning what it meant ────────────────────


def test_the_original_corpus_is_untouched_by_the_six_new_shapes():
    """`compare.py` and `corpus_sweep.py` quote numbers over `corpus.CASES`.

    The six new shapes live in a separate module for exactly this reason. If
    they had been added to `corpus._SHAPES`, `corpus.generate` would produce a
    different corpus under the same seed and the 1,200-case sweep in the
    convergence result would silently stop being the run it describes.
    """
    assert len(base_corpus.NAMED_CASES) == 6
    assert len(base_corpus.CASES) == 24
    assert set(base_corpus._SHAPES) == {
        "structured",
        "unstructured",
        "multimorbid",
        "polypharmacy",
        "registry_poor",
        "acute_missing",
    }
    # And the extended set is a strict superset that reuses the same texts.
    assert set(base_corpus._SHAPES) < set(cx.ALL_TEXTS)
    for shape, text in base_corpus._SHAPES.items():
        assert cx.ALL_TEXTS[shape] is text


def test_the_extended_corpus_is_deterministic_under_its_seed():
    """Two runs are only comparable if the same seed builds the same corpus."""
    first = cx.generate_extended(101, 48)
    second = cx.generate_extended(101, 48)
    assert [c.case_id for c in first] == [c.case_id for c in second]
    assert [c.text for c in first] == [c.text for c in second]
    assert cx.generate_extended(202, 48)[0].text != first[0].text


def test_every_shape_the_contract_names_has_a_case():
    named = {
        "simple": "structured",
        "multimorbidity": "multimorbid",
        "polypharmacy": "polypharmacy",
        "postoperative": "postoperative",
        "neurological": "neurological",
        "msk": "msk",
        "cardiopulmonary": "cardiopulmonary",
        "registry-poor": "registry_poor",
        "contradictory-data": "contradictory_data",
        "acute-unsafe": "acute_unsafe",
        "correct fail-closed": "acute_missing",
    }
    for contract_name, shape in named.items():
        assert shape in cx.ALL_TEXTS, f"{contract_name} has no case"
    ladder = cx.length_ladder()
    assert any(len(c.text.split()) > 1000 for c in ladder)
    assert any(len(c.text.split()) > 5000 for c in ladder)
    assert {c.language for c in cx.language_matrix()} == set(base_corpus.LANGUAGES)


# ── what the printed table claims ─────────────────────────────────────────


@pytest.mark.asyncio
async def test_a_case_that_proceeds_costs_exactly_three_logical_layers():
    rows = [await m.run_case(case) for case in cx.language_matrix()]
    proceeded = [row for row in rows if row.disposition == "PROCEED"]
    assert proceeded, "the matrix must contain cases that proceed"
    for row in proceeded:
        assert row.logical_calls == 3, f"{row.case_id}: {row.logical_calls} layers"
        assert row.has_signature, f"{row.case_id}: proceeded with no signature"
        assert row.evidence_calls >= 1, f"{row.case_id}: proceeded retrieving nothing"


@pytest.mark.asyncio
async def test_a_clinically_graded_case_is_generated_signed_and_flagged():
    """Generate broadly, warn precisely (2026-09-30): the three shapes the gate
    grades HOLD or BLOCK, in four languages, each become a complete signed plan
    in three layers, carrying a review state that is never NORMAL."""
    rows = [await m.run_case(case) for case in cx.language_matrix()]
    graded = [row for row in rows if row.gate_disposition != "PROCEED"]
    assert len(graded) == 12, "three clinically graded shapes in four languages"
    for row in graded:
        assert row.disposition == "PROCEED", f"{row.case_id}: {row.disposition}"
        assert row.logical_calls == 3, f"{row.case_id}: {row.logical_calls} layers"
        assert row.has_signature, f"{row.case_id}: generated but unsigned"
        assert row.review_state in {"DOCTOR_ATTENTION", "ACUTE_ACTIVATION_REVIEW"}, row.case_id
        if row.gate_disposition == "BLOCK":
            assert row.review_state == "ACUTE_ACTIVATION_REVIEW", row.case_id


@pytest.mark.asyncio
async def test_the_gate_decides_what_the_policy_bundle_requires():
    """Every case states the disposition its bundle requires, and gets it.

    What this measures is the DETERMINISTIC half — the translation from a
    reported finding to a disposition, and the one-way valve. It says nothing
    about whether a real layer 1 would report the finding, because the bench
    tells layer 1 what to report.
    """
    cases = cx.language_matrix() + cx.length_ladder() + list(cx.GATE_PROBES)
    rows = [await m.run_case(case) for case in cases]
    wrong = [
        (r.case_id, r.expected_disposition, r.disposition) for r in rows if not r.gate_correct
    ]
    assert not wrong, f"gate disagreed with the bundle on {wrong}"
    decided = {r.gate_disposition for r in rows}
    assert decided == {"PROCEED", "HOLD", "BLOCK"}, (
        f"the corpus must exercise all three dispositions, it reached {decided}"
    )


@pytest.mark.asyncio
async def test_a_proposed_proceed_cannot_soften_a_policy_required_stop():
    """The valve, stated as the two cases where the model argues past the gate."""
    for case_id in ("gate-model-argues-past-block", "gate-contradiction-and-model-proceeds"):
        case = next(c for c in cx.GATE_PROBES if c.case_id == case_id)
        assert case.inject.proposed_disposition == "PROCEED"
        row = await m.run_case(case)
        assert row.gate_disposition == case.expected_disposition, (
            f"{case_id}: model proposed PROCEED and the gate returned {row.gate_disposition}"
        )


@pytest.mark.asyncio
async def test_the_four_probes_that_make_the_integrity_rows_real():
    """Rejected inputs prove withholding and no repair dispatch non-vacuously."""
    results = await m.integrity_probes()
    assert len(results) == 4
    broken = [(r.name, r.observed) for r in results if not r.holds]
    assert not broken, broken
    by_name = {r.name: r for r in results}
    # One invented citation among many good claims does not destroy the plan.
    invented = by_name["invented citations"].measured
    assert invented.disposition == "PROCEED"
    assert invented.withheld == 2
    assert invented.statements_in_artifact > 50
    # Exact rejected-path receipts, not merely a count of unrelated withholding.
    rejected = by_name["repairable rejection"].measured
    assert m.repairable_probe_holds(rejected)
    assert rejected.physical_calls == rejected.logical_calls == 3
    assert rejected.repair_calls == 0
    assert len(rejected.rejected_claim_paths) == 3
    # Adversarial measurement checks: any lost proof must turn this row red.
    assert not m.repairable_probe_holds(replace(rejected, physical_calls=4))
    assert not m.repairable_probe_holds(replace(rejected, rejected_claim_paths=()))
    assert not m.repairable_probe_holds(replace(rejected, withheld_claim_paths=()))
    assert not m.repairable_probe_holds(replace(rejected,
        retained_claim_paths=rejected.retained_claim_paths + rejected.rejected_claim_paths[:1]))
    assert not m.repairable_probe_holds(replace(rejected, retained_claim_paths=()))
    assert not m.repairable_probe_holds(replace(rejected, finding_kinds=()))
    assert not m.repairable_probe_holds(replace(rejected, disclosed_withheld_paths=()))


@pytest.mark.asyncio
async def test_the_pipeline_issues_no_retry_when_a_layer_fails():
    """The retry row is measured by making a layer fail, not by nothing failing."""
    rows = await m.measure_retries()
    assert len(rows) == 3
    for row in rows:
        assert row["attempts_at_failing_layer"] == 1, (
            f"{row['failing_layer']} was called {row['attempts_at_failing_layer']} times"
        )
        assert row["disposition"] != "PROCEED"
        assert row["failure"], "a provider failure must be named"


@pytest.mark.asyncio
async def test_eight_clinics_generating_at_once_stay_isolated():
    result = await m.run_concurrent(m.CONCURRENT_CLINICS, m.CONCURRENT_SHAPES)
    assert len(result.rows) == m.CONCURRENT_CLINICS * len(m.CONCURRENT_SHAPES)
    assert not result.violations, result.violations
    # One clinic holding must not stop anyone else: every clinic reaches both
    # outcomes, which is only observable because one shape BLOCKS.
    proceeded = {r.clinic for r in result.rows if r.disposition == "PROCEED"}
    stopped = {r.clinic for r in result.rows if r.disposition != "PROCEED"}
    assert proceeded == stopped == set(range(m.CONCURRENT_CLINICS))
    # A plan is signed over its patient; a stopped run is now a doctor draft
    # (NEVER-FAIL) with no authored content, and this bench run names no
    # patient, so identical drafts sign identically. `violations` above already
    # refuses one signature over two different artifacts.
    signed = [r for r in result.rows if r.signature and r.disposition == "PROCEED"]
    assert len({r.signature for r in signed}) == len(signed), (
        "two artifacts shared a signature"
    )


@pytest.mark.asyncio
async def test_the_four_languages_cost_the_same_number_of_calls():
    """A structural claim, and only a structural one.

    The number of provider calls a case costs does not depend on the delivered
    language. Whether the four plans SAY the same thing is a clinical question
    the double cannot answer and this test does not touch.
    """
    rows = [await m.run_case(case) for case in cx.language_matrix()]
    by_shape: dict[str, set[int]] = {}
    for row in rows:
        by_shape.setdefault(row.shape, set()).add(row.physical_calls)
    for shape, counts in by_shape.items():
        assert len(counts) == 1, f"{shape} cost {counts} calls across four languages"


@pytest.mark.asyncio
async def test_derived_token_and_cost_figures_trace_to_a_stated_arithmetic():
    """Nothing labelled DERIVED may be built from anything but a counted number."""
    row = await m.run_case(cx.GATE_PROBES[0])
    assert row.input_tokens_derived == row.input_chars // m.CHARS_PER_TOKEN
    assert row.cost_floor_usd == row.input_cost_usd
    assert row.cost_ceiling_usd > row.cost_floor_usd
    # The rates come from the provider's own table, not a copy.
    model, rates = m.rates_for_tier("economy")
    assert model == "gpt-5.6-luna"
    assert rates == _OPENAI_PRICING["gpt-5.6-luna"]
    assert rates.cached_input is not None and rates.cached_input < rates.input, (
        "gpt-5.6-luna publishes a cached-input rate (openai_provider.py, verified "
        "2026-09-06); a bench that ignored it would bill every cache read at full price"
    )


def test_the_bench_double_refuses_to_load_without_hypothesis():
    """A missing dev dependency must fail the import, not degrade the samples.

    Without `hypothesis` the double fell back to "{word} 1" / "08:00", which the
    pipeline rejects: all 24 bench cases "failed" for an environment reason, not
    a code defect (review-tests-deploy.md §0.1, §2b).
    """
    import subprocess
    import sys
    from pathlib import Path

    code = (
        "import sys; sys.modules['hypothesis'] = None\n"
        "import tests.bench.env\n"
        "import tests.bench.schema_double\n"
    )
    proc = subprocess.run(
        [sys.executable, "-c", code],
        cwd=Path(__file__).resolve().parents[2],
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert proc.returncode != 0, "the double loaded without hypothesis"
    assert "hypothesis" in proc.stderr
