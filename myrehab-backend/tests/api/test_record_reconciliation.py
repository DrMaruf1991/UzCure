"""Two hospitals disagreeing is a finding, not a merge conflict to resolve.

v7 §18: "Never silently overwrite one hospital's clinical fact with another
hospital's conflicting fact."

v7 §76: "conflicting medication, allergy, diagnosis, lab or plan facts remain
separately represented until reconciled"; "'latest timestamp wins' is not a
universal clinical truth rule; recency is one reconciliation input".

The temptation this module resists:

    Hospital A, six months ago:  warfarin 5mg daily
    Hospital B, yesterday:       warfarin 10mg daily

Last-write-wins answers 10mg, and it will be right often enough that nobody
notices the times it is not. But B may have transcribed a patient's recollection,
or be describing a different episode. That B's row is newer says nothing about
what the patient should take tonight.

Most of the tests below are the same assertion from different angles: that no
code path picks a winner.
"""

from __future__ import annotations

import os
from datetime import datetime, timedelta, timezone

os.environ.setdefault("SECRET_KEY", "test-only-secret-key-not-for-production-use!!")
os.environ.setdefault("DATABASE_URL", "sqlite:///./test_reconciliation.db")
os.environ.setdefault("ENVIRONMENT", "test")

import pytest

from app.services.record_reconciliation import (
    STATUS_AGREED,
    STATUS_CONFLICT,
    STATUS_SINGLE_SOURCE,
    SourceFact,
    reconcile,
    safety_critical_conflicts,
    unresolved_conflicts,
)

OLD = datetime(2026, 2, 1, tzinfo=timezone.utc)
NEW = datetime(2026, 8, 20, tzinfo=timezone.utc)

RXNORM = "http://www.nlm.nih.gov/research/umls/rxnorm"


def _fact(**kw):
    params = dict(
        category="medications",
        source_organization="Hospital A",
        value="5mg daily",
        code="11289",
        code_system=RXNORM,
        display="warfarin",
        recorded_at=OLD,
    )
    params.update(kw)
    return SourceFact(**params)


# --------------------------------------------------------------------------
# The disagreement survives
# --------------------------------------------------------------------------


def test_two_hospitals_disagreeing_on_a_dose_produces_a_conflict_not_a_winner():
    """The whole module in one test."""
    out = reconcile(
        [
            _fact(source_organization="Hospital A", value="5mg daily", recorded_at=OLD),
            _fact(source_organization="Hospital B", value="10mg daily", recorded_at=NEW),
        ]
    )

    assert len(out) == 1, "same drug, same code: one subject"
    entry = out[0]
    assert entry["status"] == STATUS_CONFLICT
    assert entry["is_conflict"] is True
    assert {v["value"] for v in entry["values"]} == {"5mg daily", "10mg daily"}
    assert entry["source_organizations"] == ["Hospital A", "Hospital B"]


def test_the_newer_value_is_not_selected():
    """v7 names this directly: latest timestamp is not a clinical truth rule."""
    out = reconcile(
        [
            _fact(source_organization="Hospital A", value="5mg daily", recorded_at=OLD),
            _fact(source_organization="Hospital B", value="10mg daily", recorded_at=NEW),
        ]
    )
    entry = out[0]

    assert entry["resolved_value"] is None, "nothing may be resolved automatically"
    # Recency is still reported, because v7 calls it one input to the decision.
    assert entry["most_recent_source"]["source_organization"] == "Hospital B"
    assert "not the resolution" in entry["most_recent_source"]["note"]


def test_reversing_the_input_order_changes_nothing():
    """A merge that depended on argument order would be resolving by accident."""
    a = _fact(source_organization="Hospital A", value="5mg daily", recorded_at=OLD)
    b = _fact(source_organization="Hospital B", value="10mg daily", recorded_at=NEW)

    forward = reconcile([a, b])[0]
    backward = reconcile([b, a])[0]

    assert forward["status"] == backward["status"] == STATUS_CONFLICT
    assert forward["resolved_value"] is backward["resolved_value"] is None
    assert {v["value"] for v in forward["values"]} == {v["value"] for v in backward["values"]}


def test_a_conflict_keeps_every_source_and_its_provenance():
    """A reviewer weighs sources; they cannot weigh what was discarded."""
    out = reconcile(
        [
            _fact(
                source_organization="Hospital A",
                value="5mg daily",
                source_actor="Dr Karimov",
                provenance={"document": "discharge summary"},
            ),
            _fact(
                source_organization="Hospital B",
                value="10mg daily",
                source_actor="patient interview",
                provenance={"document": "admission note"},
            ),
        ]
    )
    values = out[0]["values"]
    assert {v["source_actor"] for v in values} == {"Dr Karimov", "patient interview"}
    assert {v["provenance"]["document"] for v in values} == {
        "discharge summary",
        "admission note",
    }


def test_three_way_disagreement_keeps_all_three():
    out = reconcile(
        [
            _fact(source_organization="A", value="5mg"),
            _fact(source_organization="B", value="10mg"),
            _fact(source_organization="C", value="7.5mg"),
        ]
    )
    assert out[0]["status"] == STATUS_CONFLICT
    assert len(out[0]["values"]) == 3


# --------------------------------------------------------------------------
# Agreement collapses, and only genuine agreement
# --------------------------------------------------------------------------


def test_two_hospitals_agreeing_collapse_into_one_corroborated_entry():
    out = reconcile(
        [
            _fact(source_organization="Hospital A", value="5mg daily"),
            _fact(source_organization="Hospital B", value="5mg daily"),
        ]
    )
    assert len(out) == 1
    assert out[0]["status"] == STATUS_AGREED
    assert out[0]["is_conflict"] is False
    assert out[0]["resolved_value"] == "5mg daily"
    assert out[0]["source_organizations"] == ["Hospital A", "Hospital B"]


def test_one_source_is_reported_as_one_source_not_as_agreement():
    """A single hospital saying something is not corroboration."""
    out = reconcile([_fact(source_organization="Hospital A")])
    assert out[0]["status"] == STATUS_SINGLE_SOURCE
    assert out[0]["resolved_value"] == "5mg daily"


@pytest.mark.parametrize("other", ["5mg daily", "5MG DAILY", "  5mg   daily  ", "5mg  daily"])
def test_formatting_differences_are_not_clinical_disagreements(other):
    """Whitespace and case are presentation. Treating them as conflict would
    bury real disagreements under noise nobody can act on."""
    out = reconcile(
        [
            _fact(source_organization="A", value="5mg daily"),
            _fact(source_organization="B", value=other),
        ]
    )
    assert out[0]["status"] == STATUS_AGREED


def test_a_difference_beyond_formatting_is_a_conflict():
    """The line has to be somewhere, and it is drawn at presentation only."""
    out = reconcile(
        [
            _fact(source_organization="A", value="5mg daily"),
            _fact(source_organization="B", value="5mg twice daily"),
        ]
    )
    assert out[0]["status"] == STATUS_CONFLICT


# --------------------------------------------------------------------------
# Deduplication only where equivalence is governed
# --------------------------------------------------------------------------


def test_uncoded_facts_are_never_merged():
    """§76 permits deterministic deduplication only under governed rules.

    Without a code there is no such rule. "Aspirin" and "Aspirin" as free text
    might be the same order or two different ones, and merging them is how a
    dose disappears.
    """
    out = reconcile(
        [
            _fact(source_organization="A", value="aspirin", code=None, code_system=None),
            _fact(source_organization="B", value="aspirin", code=None, code_system=None),
        ]
    )
    assert len(out) == 2, "no governed equivalence rule, so no merge"
    assert all(e["status"] == STATUS_SINGLE_SOURCE for e in out)


def test_the_same_code_in_different_systems_is_not_the_same_concept():
    """Code 11289 means different things in different vocabularies."""
    out = reconcile(
        [
            _fact(source_organization="A", code="11289", code_system=RXNORM),
            _fact(source_organization="B", code="11289", code_system="http://snomed.info/sct"),
        ]
    )
    assert len(out) == 2


def test_different_categories_never_merge_even_on_the_same_code():
    out = reconcile(
        [
            _fact(category="medications", code="X", code_system="s"),
            _fact(category="allergies", code="X", code_system="s"),
        ]
    )
    assert len(out) == 2


# --------------------------------------------------------------------------
# Surfacing what a clinician must act on
# --------------------------------------------------------------------------


def test_conflicts_are_listed_before_settled_facts():
    """A Patient 360 that buries the disagreement below the agreement has
    technically preserved it and practically hidden it."""
    out = reconcile(
        [
            _fact(category="allergies", code="A1", code_system="s", value="penicillin"),
            _fact(
                category="medications",
                code="M1",
                code_system="s",
                source_organization="A",
                value="5mg",
            ),
            _fact(
                category="medications",
                code="M1",
                code_system="s",
                source_organization="B",
                value="10mg",
            ),
        ]
    )
    assert out[0]["is_conflict"] is True
    assert out[0]["category"] == "medications"


def test_unresolved_conflicts_returns_only_the_disagreements():
    out = reconcile(
        [
            _fact(category="allergies", code="A1", code_system="s", value="penicillin"),
            _fact(source_organization="A", value="5mg"),
            _fact(source_organization="B", value="10mg"),
        ]
    )
    pending = unresolved_conflicts(out)
    assert len(pending) == 1
    assert pending[0]["category"] == "medications"


def test_allergy_and_medication_conflicts_are_flagged_as_safety_critical():
    """These can hurt someone before anybody gets round to reviewing them.

    A disagreement about a past procedure can wait. Acting on one version of an
    allergy while the other is true cannot.
    """
    out = reconcile(
        [
            _fact(
                category="allergies",
                code="A1",
                code_system="s",
                source_organization="A",
                value="penicillin",
            ),
            _fact(
                category="allergies",
                code="A1",
                code_system="s",
                source_organization="B",
                value="none known",
            ),
            _fact(
                category="procedures",
                code="P1",
                code_system="s",
                source_organization="A",
                value="2019",
            ),
            _fact(
                category="procedures",
                code="P1",
                code_system="s",
                source_organization="B",
                value="2020",
            ),
        ]
    )
    critical = safety_critical_conflicts(out)
    assert [c["category"] for c in critical] == ["allergies"]
    # The procedure disagreement is still preserved -- just not urgent.
    assert len(unresolved_conflicts(out)) == 2


def test_an_allergy_contradiction_is_not_smoothed_into_agreement():
    """ "penicillin" versus "none known" is the most dangerous merge there is."""
    out = reconcile(
        [
            _fact(
                category="allergies",
                code="A1",
                code_system="s",
                source_organization="A",
                value="penicillin",
                recorded_at=OLD,
            ),
            _fact(
                category="allergies",
                code="A1",
                code_system="s",
                source_organization="B",
                value="none known",
                recorded_at=NEW,
            ),
        ]
    )
    assert out[0]["is_conflict"] is True
    assert out[0]["resolved_value"] is None, "the newer 'none known' must not win"


def test_facts_with_no_timestamps_still_reconcile():
    """Missing dates are common in real exchange and must not crash or decide."""
    out = reconcile(
        [
            _fact(source_organization="A", value="5mg", recorded_at=None),
            _fact(source_organization="B", value="10mg", recorded_at=None),
        ]
    )
    assert out[0]["status"] == STATUS_CONFLICT
    assert out[0]["most_recent_source"] is None


def test_a_partially_dated_conflict_does_not_promote_the_dated_one():
    out = reconcile(
        [
            _fact(source_organization="A", value="5mg", recorded_at=None),
            _fact(source_organization="B", value="10mg", recorded_at=NEW),
        ]
    )
    assert out[0]["is_conflict"] is True
    assert out[0]["resolved_value"] is None
    # The dated source is named, because recency is an input worth showing --
    # but naming it is not choosing it.
    assert out[0]["most_recent_source"]["source_organization"] == "B"


def test_an_empty_record_set_reconciles_to_nothing():
    assert reconcile([]) == []


def test_a_long_gap_between_records_still_does_not_resolve():
    """Even a five-year-old value against yesterday's stays a conflict."""
    out = reconcile(
        [
            _fact(source_organization="A", value="5mg", recorded_at=NEW - timedelta(days=1825)),
            _fact(source_organization="B", value="10mg", recorded_at=NEW),
        ]
    )
    assert out[0]["resolved_value"] is None
