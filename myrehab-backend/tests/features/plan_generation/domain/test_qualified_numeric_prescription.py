"""Numeric schema slots must not erase a clinically meaningful qualifier."""
from copy import deepcopy

import pytest
from pydantic import ValidationError

from app.features.plan_generation.domain.entities import Exercise, PlanMetadata


@pytest.mark.parametrize('value', ['less than 60', '60-90', 'as tolerated', '60 minutes', '0.5', '60 сония', '2 ta'])
def test_non_numeric_prescription_is_not_silently_erased_or_made_exact(value):
    source = {'name': 'Recorded activity', 'rest_seconds': value}
    original = deepcopy(source)
    with pytest.raises(ValidationError):
        Exercise.model_validate(source)
    assert source == original


def test_a_qualified_plan_duration_is_not_silently_made_exact():
    with pytest.raises(ValidationError):
        PlanMetadata.model_validate({
            'patient_name': 'Fixture Person', 'patient_id': '42', 'diagnosis_short': 'Synthetic case',
            'start_date': '2026-09-06', 'post_discharge_cap_weeks': 8, 'post_discharge_note': 'Recorded context',
            'total_duration_weeks': 'up to 8',
        })


@pytest.mark.parametrize('value,expected', [('60', 60), (' 90 ', 90), (0, 0), ('', None), ('  ', None), (None, None)])
def test_plain_integer_values_and_empty_optional_values_keep_their_meaning(value, expected):
    assert Exercise(name='Recorded activity', rest_seconds=value).rest_seconds == expected
