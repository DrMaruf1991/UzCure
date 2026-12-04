"""A plan's own unapproved medication proposal is not a record of the patient.

FOUND BY THE FOUR-LANGUAGE BENCHMARK, not by luck. Build cb234ea, staging,
2026-09-07, the same 266-word knee-arthroplasty case in four languages against
one patient, run in order:

    en       succeeded              432s  4 calls
    ru       needs_clinician_input   71s  1 call
    uz       needs_clinician_input   67s  1 call
    uz-cyrl  needs_clinician_input   69s  1 call

Three of four "language failures" were nothing of the kind. English ran FIRST,
succeeded, and wrote its medication_schedule into the chart as pending,
inactive, `source='ai_plan'` rows. Layer 1 was then handed those rows as
Patient360 sources for the next run, and reported (job e657a9f1, Russian):

    FACT_CONTRADICTION — case_history states rivaroxaban 10 mg once daily,
    whereas Patient360 holds an inactive unreconciled proposal for apixaban
    5 mg twice daily. The Patient360 record does not confirm current use, but
    requires reconciliation.

...and four more like it, for atorvastatin, lisinopril, amlodipine and
gliclazide — none of which appear anywhere in the submitted case. Every one is
this system's own previous output, quoted back at it as though a clinician had
recorded it, and every one mapped to a HOLD.

A DOCTOR COULD NOT GENERATE A SECOND PLAN FOR THE SAME PATIENT.

The distinction is provenance, not medicine: `PatientMedication.source` is
`'ai_plan'` for rows this system proposed and `'doctor'` by default. A row this
system proposed, which no doctor has reconciled, is a record of what the
software suggested last time. A doctor's own unreconciled entry is real chart
data and is still supplied, unchanged.
"""

from __future__ import annotations

from pathlib import Path

SOURCE = Path(
    "app/features/plan_generation/infrastructure/patient_context_snapshot.py"
).read_text(encoding="utf-8")
_REGION = SOURCE[SOURCE.index("medications = (") : SOURCE.index("labs = (")]
# THE CODE, NOT THE PROSE. The comment beside this filter names the drugs the
# benchmark found and the fields it deliberately does not use, so a barrier that
# scanned the whole region would be asserting on its own explanation.
QUERY = "\n".join(
    line for line in _REGION.splitlines() if not line.strip().startswith("#")
)


def test_the_snapshot_excludes_the_systems_own_unreconciled_proposals():
    """THE REPRODUCTION, held on the query that builds the source set."""
    assert "ai_plan" in QUERY, "the snapshot must filter this system's own proposals"
    assert "reconciliation_status" in QUERY


def test_a_doctors_own_unreconciled_entry_is_still_supplied():
    """The filter is on PROVENANCE and reconciliation together. A doctor's
    pending entry is chart data and layer 1 must still see it — narrowing to
    `is_active` or to `reconciled` alone would drop it."""
    assert "PatientMedication.source" in QUERY
    assert "is_active" not in QUERY, "activity is not the test; provenance is"


def test_nothing_in_the_filter_names_a_drug_or_a_condition():
    """It decides whose record this is, never what the medicine means."""
    for word in ("rivaroxaban", "apixaban", "warfarin", "metformin", "insulin", "diabet"):
        assert word not in QUERY.lower(), word
