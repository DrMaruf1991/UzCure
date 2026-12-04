"""The education card 'based on <society>' trust badge must be grounded.

Regression for a silent grounding gap: evidence_source was stored verbatim from
the LLM. The model could name a society outside (or absent from) the guideline
set we grounded on, and the card would display an unearned trust badge. It must
now be validated against the provided guideline sources.
"""
from __future__ import annotations

from app.services.patient_education_generator import _validate_evidence_source

ALLOWED = ["European Stroke Organisation", "World Stroke Organization", "WHO"]


def test_validated_source_is_kept():
    src = "📋 Based on: European Stroke Organisation"
    assert _validate_evidence_source(src, ALLOWED) == src


def test_source_outside_grounding_set_is_dropped():
    # A plausible-sounding society that was NOT in the provided list → no badge.
    assert _validate_evidence_source("📋 Based on: American Heart Association", ALLOWED) is None


def test_missing_or_empty_source_is_none():
    assert _validate_evidence_source(None, ALLOWED) is None
    assert _validate_evidence_source("", ALLOWED) is None


def test_no_grounding_set_means_no_badge():
    # Without a grounding set we cannot verify the claim → drop the badge.
    assert _validate_evidence_source("📋 Based on: WHO", []) is None
    assert _validate_evidence_source("📋 Based on: WHO", None) is None
