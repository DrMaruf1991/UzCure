"""NEW-absence-predicate: the server's absence sentence reads no English words (B2B item 4).

`disclosure_localization._ABSENCE_PREDICATE` was an English keyword regex
(not stated|recorded|documented|reported|known|available) over Call 1's text:
it decided whether the server appended its own predicate. The sentence now has
one shape in every language (the server's lead, then the phrase), and ids
recorded under the earlier rendering of the same phrases are still accepted.
"""

import hashlib
import json

from app.features.plan_generation.application.disclosure_localization import (
    PREFIX,
    absence_sentence,
    disclosure_claims,
    required_disclosures,
)


def test_a_phrase_that_already_says_not_documented_gets_the_same_one_shape_sentence():
    assert absence_sentence("Allergy history is not documented.") == (
        "Not stated in the case: Allergy history is not documented."
    )
    assert absence_sentence("Allergy history") == "Not stated in the case: Allergy history."


def _legacy_snapshot(rendered):
    canonical = [{"source_kind": "assessment_missing_fact", "source_text": text} for text in rendered]
    return hashlib.sha256(
        json.dumps(canonical, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()[:32]


def test_an_answer_recorded_under_the_earlier_rendering_still_binds_to_the_same_phrases():
    phrases = ["Falls history is not stated", "Home layout"]
    assessment = {
        "_disclosure_language": "en",
        "data_quality": {"missing_required_facts": phrases, "blocking_missing_facts": []},
    }
    # The earlier server: the first phrase as written, the second with its predicate.
    recorded = _legacy_snapshot(
        ["Falls history is not stated.", "Home layout is not stated in the case."]
    )
    authored = {
        "statements": [],
        "localized_disclosures": [
            {"disclosure_id": f"absence_{recorded}_{i}", "text": f"t{i}"} for i in range(2)
        ],
    }
    claims = disclosure_claims(assessment, authored)
    assert [c["claim_path"] for c in claims] == [PREFIX + f"absence_{recorded}_{i}" for i in range(2)]
    # The rest of the run (verification, delivery) names the same ids.
    assert [r["disclosure_id"] for r in required_disclosures(assessment)] == [
        f"absence_{recorded}_{i}" for i in range(2)
    ]


def test_an_answer_for_different_phrases_is_still_refused():
    import pytest

    assessment = {
        "_disclosure_language": "en",
        "data_quality": {"missing_required_facts": ["Home layout"], "blocking_missing_facts": []},
    }
    other = _legacy_snapshot(["Smoking status is not stated in the case."])
    with pytest.raises(ValueError):
        disclosure_claims(
            assessment,
            {"statements": [], "localized_disclosures": [{"disclosure_id": f"absence_{other}_0", "text": "x"}]},
        )
