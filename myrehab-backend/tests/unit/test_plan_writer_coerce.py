"""Regression: legacy-shaped duration / phase_number must not 500 approve.

Pre-v2 job results stored `total_duration_weeks` / `phase_number` as free
text ("6 weeks", "6-8"). The approve writer called bare `int(...)` on them,
raising ValueError -> unhandled 500 on POST /api/plans/jobs/{id}/approve.
`_coerce_int` is the boundary tolerance that fixes it.
"""
import pytest

from app.features.plan_generation.infrastructure.plan_writer import _coerce_int


@pytest.mark.parametrize(
    "value,expected",
    [
        (6, 6),
        (6.9, 6),
        ("6", 6),
        ("6-8 weeks", 6),   # legacy free-text — the exact 500 trigger
        ("~6", 6),
        ("6.5", 6),
        ("Phase 2", 2),
        ("Week 3", 3),
        (None, None),
        ("", None),
        ("no digits here", None),
        (True, None),       # bool is not a meaningful int here
        (False, None),
    ],
)
def test_coerce_int(value, expected):
    assert _coerce_int(value) == expected


def test_coerce_int_default_applies_only_when_unrecoverable():
    assert _coerce_int(None, default=1) == 1
    assert _coerce_int("garbage", default=1) == 1
    assert _coerce_int("phase 4", default=1) == 4   # recovered, default ignored
    assert _coerce_int(0, default=1) == 0           # explicit 0 is a real value


def test_legacy_free_text_would_have_crashed_bare_int():
    """Documents the original failure mode: bare int() on legacy free text."""
    with pytest.raises(ValueError):
        int("6-8 weeks")
    assert _coerce_int("6-8 weeks") == 6
