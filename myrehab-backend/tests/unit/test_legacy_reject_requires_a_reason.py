"""The legacy reject body refuses an empty or blank reason."""

import pytest
from pydantic import ValidationError

from app.api.endpoints.plan_approval import RejectRequest


@pytest.mark.parametrize("reason", ["", "  "])
def test_a_blank_reason_is_refused(reason):
    with pytest.raises(ValidationError):
        RejectRequest(reason=reason)


def test_a_reason_is_kept():
    assert RejectRequest(reason="Wrong side").reason == "Wrong side"


def test_a_long_reason_is_kept_in_full():
    reason = "x" * 600
    assert RejectRequest(reason=reason).reason == reason
