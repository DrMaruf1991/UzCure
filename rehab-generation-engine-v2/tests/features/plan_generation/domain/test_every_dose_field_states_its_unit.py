"""Every dose field the review screen shows states the unit the plan entity declares it in.

`review.exercises[].dose[field].unit` comes from DOSE_FIELD_UNITS. A dose field
added to DOSE_FIELDS without a unit, or a numeric field whose entity type is no
longer a number, fails here instead of reaching the screen unlabelled.
"""

from __future__ import annotations

from app.features.plan_generation.domain.dose_applicability import DOSE_FIELD_UNITS, DOSE_FIELDS
from app.features.plan_generation.domain.entities import Exercise


def test_every_dose_field_has_exactly_one_unit():
    assert set(DOSE_FIELD_UNITS) == set(DOSE_FIELDS)


def test_a_numeric_unit_names_a_numeric_entity_field_and_text_a_text_field():
    for field, unit in DOSE_FIELD_UNITS.items():
        annotation = str(Exercise.model_fields[field].annotation)
        if unit == "text":
            assert "str" in annotation, field
        else:
            assert "int" in annotation, field


def test_the_unit_named_in_the_key_is_the_unit_stated():
    for field, unit in DOSE_FIELD_UNITS.items():
        for suffix in ("seconds", "minutes"):
            if field.endswith(suffix):
                assert unit == suffix[:-1], field
