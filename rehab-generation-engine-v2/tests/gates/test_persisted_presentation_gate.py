"""A release probe must inspect stored fidelity, not count obsolete extra calls."""
from copy import deepcopy

import pytest

from tests.gates._stack import assert_four_current_views
from tests.features.plan_generation.contract.synthetic_presentations import current_presentations


def current():
    # Explicit structural fixture, not a translation/clinical quality receipt.
    return current_presentations({"summary": "Structural probe 12", "output_language": "en"})


def test_four_bound_views_satisfy_the_structural_gate():
    assert_four_current_views(current())


@pytest.mark.parametrize("language", ["en", "ru", "uz", "uz-cyrl"])
@pytest.mark.parametrize("damage", ["missing", "stale", "corrupt_revision"])
def test_no_locale_can_silently_lack_current_fidelity(language, damage):
    result = deepcopy(current())
    views = result["__meta"]["artifact"]["plan_presentations"]["presentations"]
    if damage == "missing":
        views.pop(language)
    elif damage == "stale":
        views[language]["state"] = "STALE"
    else:
        views[language]["revision"] = "unverified-revision"
    with pytest.raises(AssertionError):
        assert_four_current_views(result)


def test_empty_legacy_body_cannot_pass_as_four_language_completion():
    with pytest.raises(AssertionError):
        assert_four_current_views({})
