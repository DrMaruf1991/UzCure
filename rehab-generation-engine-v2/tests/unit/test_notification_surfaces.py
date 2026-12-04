"""§18.2 surface taxonomy — coverage, sync with the router, and deep links.

The audit finding these cover: the doctor inbox grouped by PRIORITY, so the
eight named surfaces existed only as a frontend convention. Making the surface
backend-authoritative is only worth anything if the mapping cannot silently
fall out of date, which is what the sync test below enforces.
"""

import pytest

from app.services.notification_surfaces import (
    ACTION_REQUIRED,
    DOCTOR_SURFACES,
    INFORMATIONAL,
    PATIENT_SURFACES,
    REVIEW,
    actionability_for_event,
    build_deep_link,
    event_types_for_surface,
    known_event_types,
    surface_for_event,
)


_VALID_ACTIONABILITY = {ACTION_REQUIRED, REVIEW, INFORMATIONAL}


class TestTaxonomySync:
    def test_every_routing_rule_has_a_surface(self):
        """A new routing rule must not be addable without a surface.

        This is the guard that keeps the taxonomy honest: without it, a new
        event type silently lands in no queue at all and the doctor never
        sees it in a surface-filtered inbox.
        """
        from app.services.notification_router import ROUTING_RULES

        unmapped = sorted(e for e in ROUTING_RULES if surface_for_event(e) is None)
        assert unmapped == [], f"routing rules with no §18.2 surface: {unmapped}"

    def test_every_surface_is_a_declared_one(self):
        valid = set(DOCTOR_SURFACES) | set(PATIENT_SURFACES)
        for event in known_event_types():
            assert surface_for_event(event) in valid

    def test_every_event_has_valid_actionability(self):
        for event in known_event_types():
            assert actionability_for_event(event) in _VALID_ACTIONABILITY

    def test_unknown_event_maps_to_nothing_rather_than_guessing(self):
        """An unmapped event must return None, not a default surface.

        Defaulting would file an unknown clinical event into a real queue and
        make it look triaged when nobody has classified it.
        """
        assert surface_for_event("not_a_real_event") is None
        assert actionability_for_event("not_a_real_event") is None
        assert surface_for_event(None) is None


class TestSurfaceSeparation:
    def test_critical_and_myhub_never_overlap(self):
        """§18.2: MyHub discovery must not mix with critical patient alerts."""
        assert not (event_types_for_surface("critical") & event_types_for_surface("myhub"))

    def test_financial_surface_carries_only_money_events(self):
        """§16 requires financial notifications stay visually separated from
        clinical queues.

        This assertion previously read `== set()`, because the financial
        events did not exist yet and the only thing worth pinning was that we
        had not filed clinical events into a money queue. Now that §16's event
        types are implemented, the same intent is expressed the other way
        round: the surface holds every `finance_*` event and NOTHING ELSE, so
        neither direction of leakage can happen silently.
        """
        assert "financial" in DOCTOR_SURFACES
        on_surface = event_types_for_surface("financial")
        assert on_surface, "financial events were implemented; surface must not be empty"
        assert on_surface == {e for e in known_event_types() if e.startswith("finance_")}

    @pytest.mark.parametrize(
        "event,expected",
        [
            ("patient_emergency", "critical"),
            ("patient_alert", "critical"),
            ("plan_pending_approval", "needs_action"),
            ("adherence_summary", "review"),
            ("doctor_message", "messages"),
            ("mdt_invitation", "mdt"),
            ("doctor_news", "myhub"),
            ("eb_digest", "myhub"),
        ],
    )
    def test_doctor_events_land_on_expected_surface(self, event, expected):
        assert surface_for_event(event) == expected

    @pytest.mark.parametrize(
        "event,expected",
        [
            ("escalation_suggestion", "safety"),
            ("drug_interaction_warning", "safety"),
            ("medication_reminder", "treatment"),
            ("abnormal_vital_alert", "measurements"),
            ("plan_revised", "plan_changes"),
            ("education_micro", "mydisease"),
        ],
    )
    def test_patient_events_land_on_expected_surface(self, event, expected):
        assert surface_for_event(event) == expected

    def test_routine_content_is_never_action_required(self):
        """MyHub/MyDisease content cannot outrank clinical safety (§22.14)."""
        for event in event_types_for_surface("myhub") | event_types_for_surface("mydisease"):
            assert actionability_for_event(event) != ACTION_REQUIRED

    def test_every_critical_event_demands_action(self):
        for event in event_types_for_surface("critical"):
            assert actionability_for_event(event) == ACTION_REQUIRED


class TestDeepLinks:
    def test_known_reference_resolves_to_its_route(self):
        assert build_deep_link("rehab_plan", 42) == "/plans/42"
        assert build_deep_link("mdt_meeting", 7) == "/mdt/meetings/7"

    def test_unmapped_reference_falls_back_to_the_patient(self):
        """Landing on the right patient beats dead-ending (§12)."""
        assert build_deep_link("something_new", 5, patient_id=99) == "/patients/99"

    def test_no_reference_and_no_patient_yields_none(self):
        assert build_deep_link(None, None) is None

    def test_missing_reference_id_does_not_build_a_broken_path(self):
        """A route with a None id would 404; fall back instead."""
        assert build_deep_link("rehab_plan", None, patient_id=3) == "/patients/3"
        assert build_deep_link("rehab_plan", None) is None


class TestMessagesAndTodayStayDistinct:
    """§18.2's two structural promises about where a patient's day lands.

    Both were ungraded: the surface constants existed and one example each was
    pinned by TestSurfaceSeparation above, but nothing asserted the SETS, so a new
    machine-generated event could have been filed onto Messages — or the
    routine day scattered across four queues — without a red test.
    """

    # Author-bearing events: a person typed the words. Everything else on the
    # system is emitted by a job, a rule or a threshold.
    HUMAN_AUTHORED = {"doctor_message", "doctor_message_to_patient"}

    def test_messages_carries_human_writing_and_nothing_else(self):
        """Both directions, the shape TestTaxonomySync uses for `financial`:
        every human message is on Messages, and Messages holds nothing else.

        The failure this forecloses: a digest, a reminder or an alert filed
        onto Messages would make the patient's one human channel unreliable —
        they would learn to skim it, and miss the doctor."""
        assert event_types_for_surface("messages") == self.HUMAN_AUTHORED

    def test_no_generated_event_sits_on_messages(self):
        """The same claim from the other side, stated so it keeps its teeth
        when a second human channel is added (a nurse note, a caregiver
        reply): whatever joins Messages must not be machine-emitted."""
        generated = {
            e
            for e in known_event_types()
            if any(
                token in e
                for token in ("reminder", "digest", "alert", "summary", "tip", "preview", "nudge")
            )
        }
        assert generated, "the token list stopped matching the registry; re-derive it"
        assert generated & event_types_for_surface("messages") == set()

    def test_the_routine_day_lands_on_one_surface(self):
        """Today-first, server-side: tasks, medications, adherence and the
        tomorrow preview all resolve to `treatment`. Scattering them is what
        makes a patient hunt through queues to find out what to do today."""
        routine_day = {
            "task_reminder",
            "task_reminder_with_count",
            "medication_reminder",
            "medication_missed",
            "adherence_nudge",
            "tomorrow_preview",
            "resume_reminder",
        }
        landed = {e: surface_for_event(e) for e in routine_day}
        assert set(landed.values()) == {"treatment"}, landed

    def test_todays_informational_items_never_claim_to_need_action(self):
        """Today mixes two kinds of row: things the patient must DO (take the
        medication, do the tasks — correctly `action_required`) and things that
        merely report (a streak, tomorrow's preview). The second kind must
        never claim the first kind's urgency, or the badge stops meaning
        anything and the patient learns to ignore it.

        Written the other way round first — asserting nothing on Today is
        action_required — which was simply wrong about the product: a patient's
        own task IS an action. The invariant worth having is this one.
        """
        reporting_only = {"progress_achievement", "tomorrow_preview"}
        assert reporting_only <= event_types_for_surface("treatment")
        for event in reporting_only:
            assert actionability_for_event(event) == INFORMATIONAL, event
