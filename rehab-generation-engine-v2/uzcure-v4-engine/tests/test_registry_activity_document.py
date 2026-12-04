"""Retrieval describes the activity; diagnosis and warning text remain separate clinical evidence."""
import pytest

from uzcure_v4 import core
from uzcure_v4.registry import Registry


def test_activity_document_does_not_index_condition_or_warning_as_the_activity():
    row = {"canonical_name": "Stationary cycling", "display_name": {"en": "Stationary cycling", "ru": "Russian label"},
           "aliases": ["Exercise bike"], "body_region": "lower_limb", "category": "aerobic",
           "subcategory": "cycling", "specialty": "unrelated_specialty", "equipment_needed": ["bike", "none"],
           "applicable_conditions": ["unrelated_diagnosis"], "instructions": {"en": "Avoid jumping"}}
    assert Registry._doc(row) == "Stationary cycling Exercise bike lower limb aerobic cycling bike"


@pytest.mark.parametrize("query", ([True, False], [1], [1, 0, 0], [], [0, 0], [float('nan'), 1], None))
def test_query_vector_invalidity_is_a_typed_provider_failure(query):
    reg = Registry([{"exercise_id": "VECTOR", "canonical_name": "Fixture", "specialty": "test"}])
    reg.vecs = [[1.0, 0.0]]
    with pytest.raises(core.ProviderError):
        reg.dense(query)


def test_cosine_rank_is_independent_of_allowed_vector_norm_rounding():
    reg = Registry([{"exercise_id": "A", "canonical_name": "A", "specialty": "test"},
                    {"exercise_id": "B", "canonical_name": "B", "specialty": "test"}])
    reg.vecs = [[0.999, 0], [1.001, 0]]
    result = reg.dense([1, 0])
    assert result[0][0] == result[1][0] == 1
    assert reg.dense([3, 0]) == result
