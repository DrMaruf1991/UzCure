"""A plan edit must name the revision it was made on.

Reproduced on staging 2026-09-29 (job 825c8e86): two sessions of one doctor
opened revision 2; tab A saved (revision 3), then tab B saved its stale
document without `expected_edit_count` and got HTTP 200 (revision 4) - tab A's
change was gone with no error anywhere. With the revision quoted, the same
sequence answers 409 for tab B and keeps tab A's change.
"""

import pytest
from pydantic import ValidationError

from app.features.plan_generation.api.schemas import EditRequestDTO


def test_an_edit_without_a_revision_is_refused():
    with pytest.raises(ValidationError, match="expected_edit_count"):
        EditRequestDTO(edited_result={"plan_metadata": {}})


@pytest.mark.parametrize("value", [None, -1, "latest"])
def test_a_revision_must_be_a_non_negative_integer(value):
    with pytest.raises(ValidationError):
        EditRequestDTO(edited_result={"plan_metadata": {}}, expected_edit_count=value)


def test_a_quoted_revision_is_accepted():
    assert EditRequestDTO(edited_result={"plan_metadata": {}}, expected_edit_count=0).expected_edit_count == 0
