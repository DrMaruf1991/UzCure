"""Live Russian call392 rechecked unchanged disclosure9 after repairing7/13.

Disclosure nodes have stable identities, not numeric array indexes. Each is a
translation of its own immutable assessment source. Sharing the statements
container does not make another source's translation a repaired neighbour.
"""
from app.features.plan_generation.application.candidate_pipeline import recheck_scope


def test_independent_disclosure_identities_do_not_share_a_recheck_neighbourhood():
    prefix = "statements.disclosure_absence_0e608ca915edf9478dfe596d4096742c_"
    repaired = [prefix + "7", prefix + "13"]
    kept = [prefix + str(i) for i in range(21)]
    assert recheck_scope(repaired, kept) == [prefix + "7", prefix + "13"]


def test_repaired_disclosure_remains_independently_rechecked():
    path = "statements.disclosure_conflict_example_1"
    assert recheck_scope([path], [path]) == [path]


def test_clinical_statement_and_phase_neighbours_are_preserved():
    kept = ["statements.medication_a", "statements.medication_b", "phases.0.goal",
            "phases.0.exercises.0", "phases.1.goal"]
    assert recheck_scope(["statements.medication_a"], kept) == kept[:2]
    assert recheck_scope(["phases.0.exercises.0"], kept) == kept[2:4]


def test_clinical_statement_repair_does_not_retranslate_unchanged_source_disclosures():
    paths = ["statements.medication_a", "statements.medication_b",
             "statements.disclosure_absence_example_1"]
    assert recheck_scope([paths[0]], paths) == paths[:2]


def test_simultaneous_clinical_and_disclosure_repairs_recheck_both():
    paths = ["statements.medication_a", "statements.medication_b",
             "statements.disclosure_absence_example_1", "statements.disclosure_absence_example_2"]
    assert recheck_scope([paths[0], paths[2]], paths) == paths[:3]
