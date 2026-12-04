"""The specialty list covers the specialties Uzbekistan licenses, without duplicate entries.

OPUS-6's review of the 55-key list (coord/verdicts/integrator-backend-bf9f9cb0.md,
"Four-language titles") found that a doctor in Uzbekistan could not find their own
qualification — physiotherapist, exercise-therapy physician, psychotherapist,
narcologist, dentist — and that some titles meant different things in different
languages (Dermatologist vs Дерматовенеролог) or split one local qualification into
two entries (Анестезиолог and Реаниматолог for the single "анестезиолог-реаниматолог").

The regional source is the Uzbekistan Minister of Health order of 12.05.2021 No. 6
(Ministry of Justice registration 3303), annex 1 as amended by order No. 27 of
22.07.2023 (registration 3303-1): the nomenclature of medical specialties under which
medical activity is licensed.
"""

import pytest

from app.services.doctor_specialty import canonicalize_specialty, validate_subspecialties
from app.services.specialty_domains import (
    REGIONAL_QUALIFICATION,
    RETIRED_SPECIALTY_KEYS,
    SHARED_QUALIFICATIONS,
    SPECIALTY_DOMAINS,
    SPECIALTY_LABELS,
    SPECIALTY_SOURCES,
    parent_specialty,
)

ALL_KEYS = sorted(SPECIALTY_DOMAINS)
LOCALES = ("en", "ru", "uz", "uz-Cyrl")

# Main specialties of Order 3303 annex 1 (clinical residency / master's column) and the
# additional specialisations the review named, each with the key it must have.
REGIONAL_KEYS = {
    "physiotherapy": "Физиотерапевт",
    "exercise_therapy": "Врач по лечебной физкультуре",
    "psychotherapy": "Психотерапевт",
    "medical_psychology": "Медицинский психолог",
    "narcology": "Нарколог",
    "pediatric_anesthesiology": "Детский анестезиолог-реаниматолог",
    "pediatric_infectious_disease": "Детский инфекционист",
    "pediatric_adolescent_gynecology": "Детский и подростковый гинеколог",
    "hygiene": "Врач-гигиенист",
    "child_adolescent_hygiene": "Врач по гигиене детей и подростков",
    "communal_hygiene": "Врач по коммунальной гигиене",
    "occupational_hygiene": "Врач по гигиене труда",
    "nutritiology": "Врач-нутрициолог",
    "epidemiology": "Эпидемиолог",
    "bacteriology": "Бактериолог",
    "virology": "Вирусолог",
    "environmental_health": "Врач по гигиене окружающей среды",
    "dentistry": "Врач-стоматолог",
    "therapeutic_dentistry": "Стоматолог-терапевт",
    "prosthetic_dentistry": "Стоматолог-ортопед",
    "surgical_dentistry": "Стоматолог-хирург",
    "pediatric_dentistry": "Детский стоматолог",
    "pediatric_therapeutic_dentistry": "Детский стоматолог-терапевт",
    "pediatric_surgical_dentistry": "Детский стоматолог-хирург",
    "orthodontics": "Ортодонт",
    "dental_implantology": "Дентальный имплантолог",
    "periodontology": "Пародонтолог",
}


class TestTheRegionalSpecialtiesExist:
    @pytest.mark.parametrize(("key", "ru"), sorted(REGIONAL_KEYS.items()))
    def test_key_exists_with_its_regional_title(self, key, ru):
        assert key in SPECIALTY_DOMAINS, key
        assert SPECIALTY_LABELS[key]["ru"] == ru

    @pytest.mark.parametrize("key", ALL_KEYS)
    def test_every_key_records_its_source(self, key):
        source = SPECIALTY_SOURCES.get(key, "")
        assert source.startswith(("UZ-3303", "UEMS", "RF-700n", "UEMO/WONCA")), (key, source)

    @pytest.mark.parametrize("key", sorted(REGIONAL_KEYS))
    def test_every_regional_addition_names_its_uzbek_entry(self, key):
        assert REGIONAL_QUALIFICATION.get(key), key

    @pytest.mark.parametrize(
        ("raw", "key"),
        [
            ("Физиотерапия", "physiotherapy"),
            ("physiotherapist", "physiotherapy"),
            ("ЛФК", "exercise_therapy"),
            ("Врач ЛФК", "exercise_therapy"),
            ("Даволаш физкультураси", "exercise_therapy"),
            ("exercise therapy", "exercise_therapy"),
            ("Тиббий психотерапия", "psychotherapy"),
            ("psychotherapy", "psychotherapy"),
            ("Наркология", "narcology"),
            ("addiction medicine", "narcology"),
            ("addiction psychiatry", "narcology"),
            ("Стоматология", "dentistry"),
            ("Stomatolog", "dentistry"),
            ("dentist", "dentistry"),
            ("Терапевтик стоматология", "therapeutic_dentistry"),
            ("endodontics", "therapeutic_dentistry"),
            ("prosthodontics", "prosthetic_dentistry"),
            ("Хирургик стоматология", "surgical_dentistry"),
            ("oral surgery", "surgical_dentistry"),
            ("paediatric dentistry", "pediatric_dentistry"),
            ("Ортодонтия", "orthodontics"),
            ("orthodontist", "orthodontics"),
            ("Парадонтология", "periodontology"),
            ("periodontics", "periodontology"),
            ("Дентал имплантология", "dental_implantology"),
            ("paediatric anaesthesia", "pediatric_anesthesiology"),
            ("paediatric intensive care", "pediatric_anesthesiology"),
            ("paediatric infectious diseases", "pediatric_infectious_disease"),
            ("Болалар ва ўсмир қизлар гинекологияси", "pediatric_adolescent_gynecology"),
            ("Коммунал гигиена", "communal_hygiene"),
            ("occupational hygiene", "occupational_hygiene"),
            ("hygiene", "hygiene"),
            ("Нутрициология", "nutritiology"),
            ("virology", "virology"),
            ("Тиббий радиология", "radiology"),
            ("Ультразвуковая диагностика", "radiology"),
            ("Рентгенолог", "radiology"),
            ("Анестезиология ва реаниматология", "anesthesiology"),
            ("Реаниматолог", "anesthesiology"),
            ("Альголог", "pain_medicine"),
            ("Врач по лечению боли", "pain_medicine"),
            ("Dermatologist", "dermatology"),
            ("Детский психиатр", "child_adolescent_psychiatry"),
            # the oral and maxillofacial surgeon is still a different qualification
            ("oral and maxillofacial surgery", "oral_maxillofacial_surgery"),
            ("Юз-жағ хирургияси", "oral_maxillofacial_surgery"),
        ],
    )
    def test_regional_names_resolve(self, raw, key):
        assert parent_specialty(raw) == key, raw
        assert canonicalize_specialty(raw) == key, raw

    @pytest.mark.parametrize("raw", ["accidental injury", "incidental findings"])
    def test_words_merely_containing_dental_are_not_dentistry(self, raw):
        assert parent_specialty(raw) != "dentistry"

    def test_functional_and_ultrasound_diagnostics_are_not_separate_keys(self):
        """Order 3303 lists neither; ultrasound belongs to Тиббий радиология there."""
        assert "functional_diagnostics" not in SPECIALTY_DOMAINS
        assert "ultrasound_diagnostics" not in SPECIALTY_DOMAINS


class TestTitlesMeanTheSameInEveryLanguage:
    @pytest.mark.parametrize(
        ("key", "en", "ru", "uz", "uz_cyrl"),
        [
            (
                "dermatology",
                "Dermatovenereologist",
                "Дерматовенеролог",
                "Dermatovenerolog",
                "Дерматовенеролог",
            ),
            (
                "anesthesiology",
                "Anesthesiologist-intensivist",
                "Анестезиолог-реаниматолог",
                "Anesteziolog-reanimatolog",
                "Анестезиолог-реаниматолог",
            ),
            (
                "child_adolescent_psychiatry",
                "Child and adolescent psychiatrist",
                "Психиатр детского и подросткового возраста",
                "Bolalar va oʻsmirlar psixiatri",
                "Болалар ва ўсмирлар психиатри",
            ),
            ("radiology", "Radiologist", "Врач-радиолог", "Radiolog", "Радиолог"),
            (
                "pain_medicine",
                "Pain medicine physician (algologist)",
                "Альголог",
                "Algolog",
                "Альголог",
            ),
        ],
    )
    def test_reviewed_title(self, key, en, ru, uz, uz_cyrl):
        assert SPECIALTY_LABELS[key] == {"en": en, "ru": ru, "uz": uz, "uz-Cyrl": uz_cyrl}


class TestOneLocalQualificationIsNeverTwoAmbiguousEntries:
    """ADD-SPEC rule: a doctor never faces two entries for one local qualification
    unless each carries a title that tells them apart, and the overlap is on record."""

    def test_keys_sharing_one_regional_entry_are_declared_with_a_reason(self):
        groups: dict[str, set[str]] = {}
        for key in ALL_KEYS:
            entry = REGIONAL_QUALIFICATION.get(key)
            if entry:
                groups.setdefault(entry, set()).add(key)
        shared = {frozenset(keys) for keys in groups.values() if len(keys) > 1}
        declared = set(SHARED_QUALIFICATIONS)
        assert shared == declared, {
            "undeclared": [sorted(k) for k in shared - declared],
            "stale": [sorted(k) for k in declared - shared],
        }
        for keys, reason in SHARED_QUALIFICATIONS.items():
            assert len(reason) > 40, (sorted(keys), reason)

    @pytest.mark.parametrize("locale", LOCALES)
    def test_declared_overlaps_have_distinct_titles(self, locale):
        for keys in SHARED_QUALIFICATIONS:
            titles = {SPECIALTY_LABELS[k][locale].casefold() for k in keys}
            assert len(titles) == len(keys), (sorted(keys), locale)

    def test_regional_entries_point_at_real_keys(self):
        assert set(REGIONAL_QUALIFICATION) <= set(SPECIALTY_DOMAINS)

    def test_anesthesia_and_intensive_care_are_one_entry(self):
        """Uzbekistan licenses one qualification: Анестезиология ва реаниматология."""
        assert "intensive_care_medicine" not in SPECIALTY_DOMAINS
        assert RETIRED_SPECIALTY_KEYS == {"intensive_care_medicine": "anesthesiology"}
        ru_titles = [labels["ru"] for labels in SPECIALTY_LABELS.values()]
        assert "Реаниматолог" not in ru_titles
        assert "Анестезиолог" not in ru_titles


class TestTheRetiredKeyStaysValid:
    """intensive_care_medicine was selectable between b2543540 and this change."""

    def test_a_stored_retired_key_canonicalizes_to_its_successor(self):
        assert canonicalize_specialty("intensive_care_medicine") == "anesthesiology"

    def test_it_is_accepted_as_a_subspecialty_of_its_successor(self):
        assert validate_subspecialties("anesthesiology", ["intensive_care_medicine"]) == [
            "intensive_care_medicine"
        ]

    def test_its_feed_is_the_successors_feed(self):
        from app.services.specialty_domains import domain_terms, society_terms

        assert domain_terms("intensive_care_medicine") == SPECIALTY_DOMAINS["anesthesiology"]
        assert "ESICM" in society_terms("intensive_care_medicine")

    def test_the_catalogue_still_labels_a_stored_retired_key(self):
        from app.api.endpoints import eb_feed

        body = eb_feed.list_supported_specialties()
        assert "intensive_care_medicine" not in body["specialties"]
        assert body["labels"]["intensive_care_medicine"] == SPECIALTY_LABELS["anesthesiology"]

    def test_myhub_content_for_the_successor_reaches_a_doctor_holding_the_retired_key(self):
        from types import SimpleNamespace

        # MyHub scoping moved to the shared rule in app/services/myhub_scope.py (OPUS-9,
        # 46cfe795); the retired key reaches its successor through parent_specialty().
        from app.services.myhub_scope import specialty_scope

        doctor = SimpleNamespace(
            specialty_status="verified", specialty="intensive_care_medicine", subspecialties=[]
        )
        scope = specialty_scope(doctor)
        assert scope is not None and scope.matches(["anesthesiology"])


class TestStoredPairsKeepValidatingAfterThisSplit:
    @pytest.mark.parametrize(
        ("specialty", "subs"),
        [
            ("rehabilitation", ["physiotherapy"]),
            ("psychiatry", ["addiction psychiatry"]),
            ("anesthesiology", ["paediatric anaesthesia"]),
            ("infectious_disease", ["paediatric infectious diseases"]),
            ("obstetrics_gynecology", ["paediatric gynaecology"]),
        ],
    )
    def test_pair_valid_under_the_28_key_table_still_validates(self, specialty, subs):
        assert validate_subspecialties(specialty, subs) == subs
