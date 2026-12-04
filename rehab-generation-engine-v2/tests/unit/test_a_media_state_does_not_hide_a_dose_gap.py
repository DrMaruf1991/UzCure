"""A media state says nothing about whether a dose applies.

LEDGER A06-3. `applicability_for_exercise` read ``media_state ==
"not_required"`` as "this is an education item" and marked a blank intensity,
progression and regression ``not_applicable``. ``not_required`` is set from the
registry's ``video_status`` (registry_binding: "the registry states this
movement needs no demonstration"), which is a fact about MEDIA: a walking,
breathing or pacing task needs no demonstration and still has an intensity and
a progression. The proxy turned those gaps into "not applicable" and the
review screen's missing-dose count could not see them.

Root: dose_applicability.py:114 / 180-186 derived a prescription property from
a media property. The plan carries no item-type field, so no other signal can
stand in for it: a blank intensity, progression or regression is ``missing``
for every item, and the doctor decides.
"""

from __future__ import annotations

from app.features.plan_generation.domain.dose_applicability import (
    annotate_dose_applicability,
    applicability_for_exercise,
)


def test_a_blank_intensity_on_a_no_demonstration_item_is_never_not_applicable():
    # REWRITTEN 2026-10-11 (root UI-R2): the authoring schema allows this blank
    # (domain/entities.Exercise), so it is `not_stated_ok`, never a "missing"
    # task from a fixed FITT template (staging: 42 of 70 "missing" cells on 24
    # exercises were schema-allowed blanks). A06-3 still holds: the media
    # state never turns it into `not_applicable`.
    item = {"name": "walk", "duration_minutes": 10, "media_state": "not_required"}
    result = annotate_dose_applicability({"phases": [{"phase_number": 1, "exercises": [item]}]})
    states = result["phases"][0]["exercises"][0]["dose_applicability"]
    for field in ("intensity", "progression", "regression"):
        assert states[field] == {"state": "not_stated_ok", "reason": "schema_optional"}, (field, states[field])


def test_media_state_never_changes_any_dose_state():
    for item in ({"reps": 8, "sets": 3}, {"duration_minutes": 5}, {}):
        states = {
            media: applicability_for_exercise({**item, "media_state": media})
            for media in ("available", "not_required", "unavailable")
        }
        assert states["available"] == states["not_required"] == states["unavailable"], item
