"""THE DOCTOR'S DECISION LIST HOLDS ONLY DECISIONS (UI-R9, owner 2026-10-11).

Staging stroke job bdd24020 showed 30 review rows; on release 1a692ba the same
stored plan still projected 25 queue items (counts.total=25) of which ONE was a
decision. The other 24 were editable notes, audit records, the start date and
one "accept without video" question per exercise: the server itself said the
plan had 25 tasks, and the web is forbidden to recount.

Invariant, over every contract scenario through the real job read:

* every `decision_queue` item is a safety decision or blocks approval;
* every other review record is a read-only `notes` entry that never blocks;
* no media question exists anywhere (a missing video is never a task, media
  rule 2): media state lives on `review.exercises[].media`;
* `counts` count the decision list; `counts.notes` counts the notes.
"""

from __future__ import annotations

import pytest

from tests.features.plan_generation.contract.scenarios import SCENARIOS, result_of, route_client


@pytest.fixture
def api(monkeypatch):
    return route_client(monkeypatch)


def _review(api, scenario) -> dict:
    client, factory = api
    from tests.features.plan_generation.api import review_route_harness as harness

    harness.add_job(factory, job_id=f"decisions-{scenario.name}", result=result_of(scenario), status=scenario.status,
                    edit_count=scenario.edit_count, request_payload={"output_language": scenario.language})
    return client.get(f"/api/plans/jobs/decisions-{scenario.name}").json()["review"]


@pytest.mark.parametrize("s", [s for s in SCENARIOS if s.via_route], ids=lambda s: s.name)
def test_the_decision_list_holds_only_decisions(api, s):
    review = _review(api, s)
    queue, notes = review["decision_queue"], review["notes"]
    assert [i["id"] for i in queue if not (i["gate"] == "safety_decision" or i["blocks_approval"])] == []
    assert [n["id"] for n in notes if n["blocks_approval"] or n["gate"] == "safety_decision"] == []
    assert [i["id"] for i in queue + notes if i["kind"] == "media"] == []
    assert review["counts"]["total"] == len(queue)
    assert review["counts"]["blocking"] == sum(1 for i in queue if i["blocks_approval"])
    assert review["counts"]["notes"] == len(notes)
    assert review["counts"]["notes_by_gate"] == {
        gate: sum(1 for n in notes if n["gate"] == gate) for gate in ("editable_field", "record")
    }


def test_engine_process_states_are_notes_not_decisions(api):
    by_name = {s.name: s for s in SCENARIOS}
    for name, kind in (
        ("process_state_timeline_unconfirmed", "timeline"),
        ("process_state_exercise_draft_unconfirmed", "exercise_draft"),
        ("process_state_disclosure_unconfirmed", "disclosure"),
        ("process_state_source_preparation_unreviewed", "source_preparation"),
        ("start_date_default", "start_date"),
    ):
        review = _review(api, by_name[name])
        assert kind not in {i["kind"] for i in review["decision_queue"]}, name
        assert kind in {n["kind"] for n in review["notes"]}, name


def test_media_state_stays_on_the_exercise_and_is_never_a_question(api):
    review = _review(api, {s.name: s for s in SCENARIOS}["all_media_states"])
    assert review["exercises"] and all("media" in e for e in review["exercises"])
    assert "media" not in {i["kind"] for i in review["decision_queue"] + review["notes"]}
