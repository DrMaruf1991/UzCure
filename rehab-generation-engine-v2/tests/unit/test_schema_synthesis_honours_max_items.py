"""A03-O2: the fixture's schema synthesis honours `maxItems`, including 0.

`synthesise` emitted max(minItems, 1) items whatever `maxItems` said, so an
array the schema closes (`maxItems: 0`, the shape c855065 uses for a stage that
must answer with no items) got one synthesised item and the fixture answered
with content the contract forbids.
"""

from __future__ import annotations

import pytest
from jsonschema import Draft202012Validator

from app.features.plan_generation.infrastructure.schema_synthesis import (
    SchemaSynthesisError,
    synthesise,
)


@pytest.mark.parametrize(
    "schema,length",
    [
        ({"type": "array", "items": {"type": "string"}, "maxItems": 0}, 0),
        ({"type": "array", "items": {"type": "string"}, "minItems": 0, "maxItems": 0}, 0),
        ({"type": "array", "items": {"type": "string"}}, 1),
        ({"type": "array", "items": {"type": "string"}, "minItems": 3, "maxItems": 5}, 3),
        ({"type": "array", "items": {"type": "integer"}, "maxItems": 1}, 1),
    ],
)
def test_synthesised_arrays_satisfy_their_bounds(schema, length):
    value = synthesise(schema)
    assert len(value) == length
    assert not list(Draft202012Validator(schema).iter_errors(value))


def test_an_unsatisfiable_array_is_refused_not_answered():
    with pytest.raises(SchemaSynthesisError):
        synthesise({"type": "array", "items": {"type": "string"}, "minItems": 2, "maxItems": 1})


def test_a_closed_array_inside_an_object_validates():
    schema = {
        "type": "object",
        "required": ["items"],
        "properties": {"items": {"type": "array", "items": {"type": "string"}, "maxItems": 0}},
        "additionalProperties": False,
    }
    value = synthesise(schema)
    assert value == {"items": []}
    assert not list(Draft202012Validator(schema).iter_errors(value))
