"""A doctor's evidence feed must cover their specialty, not the rehab slice of it.

The defect these tests lock out: a cardiologist's PubMed query was built as

    (cardiology rehabilitation) AND (rehabilitation)
      AND (rehabilitation OR physical therapy) AND ...

three independent AND clauses, each narrowing to rehabilitation, so general
cardiology and cardiac surgery could not appear no matter how much evidence
existed. Verified live: all 12 rows in the production feed carried
specialty='rehabilitation'.

The rule has to hold for EVERY specialty and subspecialty, not a listed few, so
the tests below assert the general property (never substitute rehabilitation,
always resolve to a real parent domain) across a broad sample of world
specialties rather than checking a handful of favourites.
"""

import pytest

from app.services.specialty_domains import (
    SPECIALTY_DOMAINS,
    combined_domain_query,
    combined_domain_terms,
    combined_society_terms,
    SPECIALTY_SOCIETIES,
    domain_query,
    domain_terms,
    parent_specialty,
    society_terms,
)


class TestNeverSubstitutesRehabilitation:
    """The core invariant. This is the bug, stated as a property."""

    @pytest.mark.parametrize("specialty", sorted(SPECIALTY_DOMAINS))
    def test_no_curated_specialty_leaks_rehab(self, specialty):
        if specialty == "rehabilitation":
            return  # the one specialty for which rehab IS the domain
        terms = domain_terms(specialty)
        assert terms, specialty
        assert not any("rehab" in t.lower() for t in terms), (specialty, terms)
        assert not any("physical therapy" in t.lower() for t in terms), (specialty, terms)

    @pytest.mark.parametrize(
        "specialty",
        [
            "astrology",  # not a medical specialty at all
            "quantum medicine",
            "",
            None,
            "   ",
            "unlisted subspecialty of nothing",
        ],
    )
    def test_unknown_input_never_becomes_rehabilitation(self, specialty):
        terms = domain_terms(specialty)
        assert not any("rehab" in t.lower() for t in terms), (specialty, terms)

    def test_rehabilitation_itself_still_resolves_to_rehab(self):
        assert any("rehabilitation" in t for t in domain_terms("rehabilitation"))
        assert any("rehabilitation" in t for t in domain_terms("physiatry"))


class TestTheReportedCase:
    """A cardiologist gets cardiology AND cardiac surgery — the exact ask."""

    def test_cardiologist_receives_cardiology_and_cardiac_surgery(self):
        terms = [t.lower() for t in domain_terms("cardiology")]
        assert any("cardiology" in t for t in terms)
        assert any("cardiac surgery" in t for t in terms)
        assert not any("rehab" in t for t in terms)

    def test_cardiology_query_is_not_intersected_with_rehab(self):
        q = domain_query("cardiology").lower()
        assert "cardiology" in q and "cardiac surgery" in q
        assert "rehabilitation" not in q

    def test_radiologist_gets_the_named_societies(self):
        # The societies named in the request: ESR, ESGAR, ASNR, ESOR, RSNA.
        s = society_terms("radiology")
        for expected in ("ESR", "ESGAR", "ASNR", "ESOR", "RSNA"):
            assert expected in s, (expected, s)


class TestEverySubspecialtyInTheWorld:
    """Subspecialties must inherit a parent, not fall through to nothing."""

    @pytest.mark.parametrize(
        "subspecialty,expected_parent",
        [
            ("interventional cardiology", "cardiology"),
            ("paediatric interventional cardiology", "cardiology"),
            # 2026-09-17: cardiac surgery, neurosurgery and neonatology became
            # their own keys (UEMS sections / ETR), so these three re-parent
            # deliberately. A neurologist who stored "neurosurgery" still
            # validates: test_specialty_vocabulary.TestStoredClassificationsKeepValidating.
            ("cardiothoracic surgery", "cardiac_surgery"),
            ("electrophysiology", "cardiology"),
            ("neuroradiology", "radiology"),
            ("interventional radiology", "radiology"),
            ("abdominal imaging", "radiology"),
            ("neurosurgery", "neurosurgery"),
            ("vascular neurology", "neurology"),
            ("orthopedic oncology", "orthopedics"),
            ("spine surgery", "orthopedics"),
            ("paediatric nephrology", "nephrology"),
            ("hepatology", "gastroenterology"),
            ("gynaecologic oncology", "obstetrics_gynecology"),
            ("neonatology", "neonatology"),
            ("haematology", "hematology"),
            ("anaesthesiology", "anesthesiology"),
            ("respiratory medicine", "pulmonology"),
            ("geriatric psychiatry", "psychiatry"),
            ("paediatric dermatology", "dermatology"),
            ("infectious diseases", "infectious_disease"),
            ("emergency medicine", "emergency_medicine"),
            ("clinical immunology", "immunology"),
            # "Физиотерапия" is its own key since 2026-09-17 (RF Order 700n; grouped
            # under Реабилитология in Uzbekistan's Order 3303, with its own title).
            # "physiatry" still resolves to rehabilitation (see above).
            ("physiotherapy", "physiotherapy"),
        ],
    )
    def test_subspecialty_resolves_to_parent(self, subspecialty, expected_parent):
        assert parent_specialty(subspecialty) == expected_parent, subspecialty

    @pytest.mark.parametrize(
        "subspecialty",
        [
            "interventional cardiology",
            "neuroradiology",
            "gynaecologic oncology",
            "paediatric interventional cardiology",
            "cardiothoracic surgery",
        ],
    )
    def test_subspecialty_keeps_its_own_words_first(self, subspecialty):
        """A neuroradiologist should not lose 'neuroradiology' to 'radiology'."""
        terms = domain_terms(subspecialty)
        assert terms[0] == subspecialty.lower().replace("_", " ")

    @pytest.mark.parametrize(
        "subspecialty", ["neuroradiology", "interventional radiology", "abdominal imaging"]
    )
    def test_subspecialty_inherits_parent_societies(self, subspecialty):
        assert "RSNA" in society_terms(subspecialty), subspecialty

    def test_longest_stem_wins_over_a_shorter_one(self):
        # "paediatric neurosurgery" contains "surg", "paediatr" and "neurosurg";
        # the discipline stem wins. (Was asserted on "neurosurgery" -> neurology,
        # which is an exact key since 2026-09-17 and so no longer tests stems.)
        assert parent_specialty("paediatric neurosurgery") == "neurosurgery"
        # and a plain surgeon still lands on general surgery
        assert parent_specialty("general surgery") == "general_surgery"


class TestShape:
    def test_every_curated_specialty_has_nonempty_domains(self):
        for k, v in SPECIALTY_DOMAINS.items():
            assert v and all(isinstance(t, str) and t.strip() for t in v), k

    def test_every_society_entry_maps_to_a_known_domain(self):
        unknown = set(SPECIALTY_SOCIETIES) - set(SPECIALTY_DOMAINS)
        assert not unknown, f"societies for specialties with no domain: {unknown}"

    def test_domain_query_is_or_joined_and_quoted(self):
        q = domain_query("nephrology")
        assert q.startswith('"') and " OR " in q

    def test_empty_specialty_yields_empty_query(self):
        assert domain_query("") == ""
        assert domain_query(None) == ""
        assert domain_terms(None) == ()


class TestSubspecialtiesWidenTheSearch:
    """DoctorEBPreferences.subspecialties existed all along and was never read.

    A cardiologist who also declared electrophysiology got neither term added.
    These lock the combining rules: the doctor's own specialty leads, every
    declared subspecialty contributes, duplicates collapse, and rehabilitation
    is still never substituted.
    """

    def test_subspecialties_add_their_domains(self):
        terms = combined_domain_terms("cardiology", ["neuroradiology"])
        low = [t.lower() for t in terms]
        assert any("cardiac surgery" in t for t in low)
        assert any("neuroradiology" in t for t in low)

    def test_the_primary_specialty_leads(self):
        terms = combined_domain_terms("cardiology", ["radiology"])
        assert terms[0] == "cardiology"

    def test_duplicates_collapse(self):
        terms = combined_domain_terms("cardiology", ["cardiology", "interventional cardiology"])
        assert len(terms) == len(set(terms))

    @pytest.mark.parametrize("junk", [None, [], ["", "   ", None, 5]])
    def test_junk_subspecialties_are_ignored(self, junk):
        assert combined_domain_terms("cardiology", junk) == domain_terms("cardiology")

    def test_societies_are_unioned_without_duplicates(self):
        socs = combined_society_terms("radiology", ["neuroradiology", "cardiology"])
        assert "RSNA" in socs and "ESC" in socs
        assert len(socs) == len(set(socs))

    def test_query_is_or_joined_across_everything(self):
        q = combined_domain_query("cardiology", ["neuroradiology"])
        assert " OR " in q and '"cardiology"' in q and '"neuroradiology"' in q
        assert "rehabilitation" not in q.lower()

    def test_subspecialty_only_doctor_still_gets_a_query(self):
        """Specialty empty but a subspecialty declared must not yield nothing."""
        assert combined_domain_query("", ["interventional cardiology"])

    def test_rehab_is_never_substituted_for_any_combination(self):
        for spec, subs in [
            ("cardiology", ["electrophysiology"]),
            ("radiology", ["neuroradiology", "abdominal imaging"]),
            ("", ["paediatric nephrology"]),
        ]:
            terms = combined_domain_terms(spec, subs)
            assert not any("rehab" in t.lower() for t in terms), (spec, subs, terms)


def test_every_specialty_has_an_en_ru_uz_uz_cyrl_label():
    """Four locales since 2026-09-17 (ADD-SPEC-001): the product ships uz-Cyrl too,
    and a missing column made the web keep its own copy of the names."""
    from app.services.specialty_domains import SPECIALTY_DOMAINS, SPECIALTY_LABELS

    assert set(SPECIALTY_LABELS) == set(SPECIALTY_DOMAINS)
    assert all(
        set(v) == {"en", "ru", "uz", "uz-Cyrl"} and all(v.values())
        for v in SPECIALTY_LABELS.values()
    )
