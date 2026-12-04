"""The doctor-specialty vocabulary covers every recognised medical specialty.

ADD-SPEC-006 / ADD-SPEC-008 (user addendum 2026-09-17). A doctor chooses their
specialty from this list at sign-in, and MyHub (news, board exams, clinical
cases, congress/CME) is scoped to it. The list had 28 keys: a neurosurgeon, a
vascular surgeon or a pathologist had nothing to choose, and "neurosurgery"
silently resolved to neurology, "sports medicine" to orthopedics, "allergology"
to immunology, "neonatology" to paediatrics.

These tests state the contract as properties over EVERY key, so a key added
later without a label, a domain, a society list or a self-resolution fails here.
They also pin that stored classifications written under the 28-key vocabulary
keep validating after the split.
"""

import re

import pytest

from app.services.doctor_specialty import canonicalize_specialty, validate_subspecialties
from app.services.specialty_domains import (
    SPECIALTY_DOMAINS,
    SPECIALTY_LABELS,
    SPECIALTY_SOCIETIES,
    domain_terms,
    parent_specialty,
    society_terms,
)

LOCALES = ("en", "ru", "uz", "uz-Cyrl")

# The 28 keys stored Doctor.specialty rows were written with. They may never be
# renamed or removed: every one of them is live data.
LEGACY_KEYS = frozenset(
    {
        "anesthesiology",
        "cardiology",
        "dermatology",
        "emergency_medicine",
        "endocrinology",
        "family_medicine",
        "gastroenterology",
        "general_surgery",
        "geriatrics",
        "hematology",
        "immunology",
        "infectious_disease",
        "internal_medicine",
        "nephrology",
        "neurology",
        "obstetrics_gynecology",
        "oncology",
        "ophthalmology",
        "orthopedics",
        "otolaryngology",
        "pain_medicine",
        "pediatrics",
        "psychiatry",
        "pulmonology",
        "radiology",
        "rehabilitation",
        "rheumatology",
        "urology",
    }
)

# Specialties the 28-key list had no place for (UEMS specialist sections and
# MJCs, plus national-list specialties used in Uzbekistan's health system).
NEW_KEYS = frozenset(
    {
        "allergology",
        "cardiac_surgery",
        "child_adolescent_psychiatry",
        "clinical_neurophysiology",
        "clinical_pharmacology",
        "forensic_medicine",
        "laboratory_medicine",
        "medical_genetics",
        "medical_microbiology",
        "neonatology",
        "neurosurgery",
        "nuclear_medicine",
        "occupational_medicine",
        "oral_maxillofacial_surgery",
        "palliative_medicine",
        "pathology",
        "pediatric_surgery",
        "phthisiology",
        "plastic_surgery",
        "public_health",
        "radiation_oncology",
        "sports_medicine",
        "thoracic_surgery",
        "transfusion_medicine",
        "traumatology",
        "vascular_surgery",
    }
)

ALL_KEYS = sorted(SPECIALTY_DOMAINS)

_CYRILLIC = re.compile(r"[Ѐ-ӿ]")
_LATIN = re.compile(r"[A-Za-z]")


class TestTheVocabularyIsComplete:
    def test_no_legacy_key_was_renamed_or_removed(self):
        missing = LEGACY_KEYS - set(SPECIALTY_DOMAINS)
        assert not missing, f"stored specialty keys disappeared: {sorted(missing)}"

    def test_every_recognised_specialty_is_a_key(self):
        missing = NEW_KEYS - set(SPECIALTY_DOMAINS)
        assert not missing, f"specialties with no key: {sorted(missing)}"

    def test_labels_domains_and_societies_cover_the_same_keys(self):
        assert set(SPECIALTY_LABELS) == set(SPECIALTY_DOMAINS)
        assert set(SPECIALTY_SOCIETIES) == set(SPECIALTY_DOMAINS)


class TestEveryKeyHasOneNameInFourLanguages:
    @pytest.mark.parametrize("key", ALL_KEYS)
    def test_exactly_four_non_empty_labels(self, key):
        labels = SPECIALTY_LABELS[key]
        assert set(labels) == set(LOCALES), (key, sorted(labels))
        for locale in LOCALES:
            assert isinstance(labels[locale], str) and labels[locale].strip(), (key, locale)
            assert labels[locale] == labels[locale].strip(), (key, locale)

    @pytest.mark.parametrize("key", ALL_KEYS)
    def test_cyrillic_locales_are_cyrillic_and_latin_locales_latin(self, key):
        labels = SPECIALTY_LABELS[key]
        for locale in ("ru", "uz-Cyrl"):
            assert _CYRILLIC.search(labels[locale]), (key, locale, labels[locale])
            assert not _LATIN.search(labels[locale]), (key, locale, labels[locale])
        for locale in ("en", "uz"):
            assert _LATIN.search(labels[locale]), (key, locale, labels[locale])
            assert not _CYRILLIC.search(labels[locale]), (key, locale, labels[locale])

    @pytest.mark.parametrize("key", ALL_KEYS)
    def test_uzbek_latin_uses_the_official_okina_not_an_apostrophe(self, key):
        """O'zbek lotin alifbosi writes oʻ/gʻ with U+02BB; the web table does too."""
        label = SPECIALTY_LABELS[key]["uz"]
        assert not re.search(r"[‘’'`]", label), (key, label)

    @pytest.mark.parametrize("locale", LOCALES)
    def test_no_two_keys_share_a_name(self, locale):
        """One name per specialty, and one specialty per name, in each language."""
        seen: dict[str, str] = {}
        for key in ALL_KEYS:
            name = SPECIALTY_LABELS[key][locale].casefold()
            assert name not in seen, (locale, name, seen.get(name), key)
            seen[name] = key


# ADD-SPEC-008: the doctor picks what they ARE ("Neurologist"), not a field
# ("Neurology"). No key needs an exception: every specialty has a person title.
_FIELD_ENDINGS_EN = ("ology", "ics", "iatry", "medicine", "surgery", "diseases", "care")
_PERSON_ENDINGS_EN = ("ist", "ian", "surgeon", "physician", "specialist", "examiner")
_FIELD_ENDINGS_RU = ("логия", "ика", "иатрия", "хирургия", "медицина", "терапия", "болезни")
_FIELD_ENDINGS_UZ = ("logiya", "iya", "jarrohlik", "tibbiyot", "tibbiyoti", "kasalliklar")
_FIELD_ENDINGS_UZ_CYRL = ("логия", "ия", "жарроҳлик", "тиббиёт", "тиббиёти", "касалликлар")
TITLE_EXCEPTIONS: dict[str, str] = {}


def _head(label: str) -> str:
    """The label without a trailing parenthetical such as "(ENT)"."""
    return re.sub(r"\s*\([^)]*\)\s*$", "", label).strip().casefold()


class TestLabelsArePractitionerTitles:
    @pytest.mark.parametrize("key", ALL_KEYS)
    def test_english_label_names_a_person(self, key):
        if key in TITLE_EXCEPTIONS:
            pytest.skip(TITLE_EXCEPTIONS[key])
        head = _head(SPECIALTY_LABELS[key]["en"])
        assert not head.endswith(_FIELD_ENDINGS_EN), (key, head)
        assert head.endswith(_PERSON_ENDINGS_EN), (key, head)

    @pytest.mark.parametrize("key", ALL_KEYS)
    def test_russian_and_uzbek_labels_are_not_field_names(self, key):
        if key in TITLE_EXCEPTIONS:
            pytest.skip(TITLE_EXCEPTIONS[key])
        labels = SPECIALTY_LABELS[key]
        assert not _head(labels["ru"]).endswith(_FIELD_ENDINGS_RU), (key, labels["ru"])
        assert not _head(labels["uz"]).endswith(_FIELD_ENDINGS_UZ), (key, labels["uz"])
        assert not _head(labels["uz-Cyrl"]).endswith(_FIELD_ENDINGS_UZ_CYRL), (
            key,
            labels["uz-Cyrl"],
        )

    @pytest.mark.parametrize(
        ("key", "en", "ru", "uz", "uz_cyrl"),
        [
            ("neurology", "Neurologist", "Невролог", "Nevrolog", "Невролог"),
            ("cardiology", "Cardiologist", "Кардиолог", "Kardiolog", "Кардиолог"),
            ("traumatology", "Traumatologist", "Травматолог", "Travmatolog", "Травматолог"),
            (
                "family_medicine",
                "Family physician",
                "Семейный врач",
                "Oilaviy shifokor",
                "Оилавий шифокор",
            ),
            ("internal_medicine", "Internist", "Терапевт", "Terapevt", "Терапевт"),
        ],
    )
    def test_the_titles_the_user_named(self, key, en, ru, uz, uz_cyrl):
        assert SPECIALTY_LABELS[key] == {"en": en, "ru": ru, "uz": uz, "uz-Cyrl": uz_cyrl}


class TestEveryKeyDrivesItsOwnContent:
    @pytest.mark.parametrize("key", ALL_KEYS)
    def test_key_resolves_to_itself(self, key):
        assert parent_specialty(key) == key
        assert canonicalize_specialty(key) == key

    @pytest.mark.parametrize("key", ALL_KEYS)
    def test_key_has_its_own_domain_terms(self, key):
        terms = SPECIALTY_DOMAINS[key]
        assert len(terms) >= 2, key
        assert all(isinstance(t, str) and t.strip() and t == t.lower() for t in terms), key
        assert domain_terms(key) == terms
        if key != "rehabilitation":
            assert not any("rehab" in t or "physical therapy" in t for t in terms), (key, terms)

    @pytest.mark.parametrize("key", ALL_KEYS)
    def test_key_has_guideline_societies(self, key):
        societies = SPECIALTY_SOCIETIES[key]
        assert societies, f"{key} has no guideline-issuing body"
        assert len(set(societies)) == len(societies), key
        assert society_terms(key) == societies

    def test_no_two_keys_share_one_domain(self):
        """A split that copied its old parent's terms would scope nothing."""
        seen: dict[tuple[str, ...], str] = {}
        for key in ALL_KEYS:
            terms = tuple(sorted(SPECIALTY_DOMAINS[key]))
            assert terms not in seen, (key, seen.get(terms))
            seen[terms] = key


class TestEveryNameAndSpellingResolves:
    def test_no_name_points_at_two_keys(self):
        from app.services.specialty_domains import NAME_CONFLICTS

        assert NAME_CONFLICTS == []

    @pytest.mark.parametrize("key", ALL_KEYS)
    @pytest.mark.parametrize("locale", LOCALES)
    def test_each_display_name_resolves_to_its_key(self, key, locale):
        """A client that sends the name it shows still gets the key back."""
        assert parent_specialty(SPECIALTY_LABELS[key][locale]) == key
        assert canonicalize_specialty(SPECIALTY_LABELS[key][locale]) == key

    @pytest.mark.parametrize(
        ("raw", "key"),
        [
            # English spellings, specialties and subspecialties
            ("neurosurgery", "neurosurgery"),
            ("paediatric neurosurgery", "neurosurgery"),
            ("spinal neurosurgery", "neurosurgery"),
            ("cardiothoracic surgery", "cardiac_surgery"),
            ("cardiac surgery", "cardiac_surgery"),
            ("cardiovascular surgery", "cardiac_surgery"),
            ("thoracic surgery", "thoracic_surgery"),
            ("vascular surgery", "vascular_surgery"),
            ("endovascular surgery", "vascular_surgery"),
            ("plastic and reconstructive surgery", "plastic_surgery"),
            ("plastic surgery", "plastic_surgery"),
            ("paediatric surgery", "pediatric_surgery"),
            ("pediatric surgery", "pediatric_surgery"),
            ("neonatal surgery", "pediatric_surgery"),
            ("oral and maxillofacial surgery", "oral_maxillofacial_surgery"),
            ("oro-maxillo-facial surgery", "oral_maxillofacial_surgery"),
            ("allergology", "allergology"),
            ("allergy", "allergology"),
            ("paediatric allergology", "allergology"),
            ("medical genetics", "medical_genetics"),
            ("clinical genetics", "medical_genetics"),
            ("nuclear medicine", "nuclear_medicine"),
            ("histopathology", "pathology"),
            ("anatomic pathology", "pathology"),
            ("pathological anatomy", "pathology"),
            ("laboratory medicine", "laboratory_medicine"),
            ("clinical biochemistry", "laboratory_medicine"),
            ("clinical chemistry", "laboratory_medicine"),
            ("medical microbiology", "medical_microbiology"),
            # 2026-09-17 (review): bacteriology, virology and epidemiology are
            # their own qualifications in Uzbekistan's nomenclature (Order 3303
            # items 37-39), so they no longer fold into microbiology/public health.
            ("bacteriology", "bacteriology"),
            ("radiation oncology", "radiation_oncology"),
            ("radiotherapy", "radiation_oncology"),
            ("occupational medicine", "occupational_medicine"),
            ("occupational health", "occupational_medicine"),
            ("sports medicine", "sports_medicine"),
            ("sport medicine", "sports_medicine"),
            ("public health", "public_health"),
            ("epidemiology", "epidemiology"),
            ("clinical pharmacology", "clinical_pharmacology"),
            ("neonatology", "neonatology"),
            ("neonatal intensive care", "neonatology"),
            ("child and adolescent psychiatry", "child_adolescent_psychiatry"),
            ("child psychiatry", "child_adolescent_psychiatry"),
            ("clinical neurophysiology", "clinical_neurophysiology"),
            # Uzbekistan licenses ONE qualification, "Анестезиология ва
            # реаниматология" (Order 3303 item 2): intensive care is the
            # anesthesiology key, and the short-lived intensive_care_medicine
            # key is retired into it.
            ("intensive care medicine", "anesthesiology"),
            ("critical care", "anesthesiology"),
            ("intensivist", "anesthesiology"),
            ("intensive_care_medicine", "anesthesiology"),
            ("palliative care", "palliative_medicine"),
            ("forensic medicine", "forensic_medicine"),
            ("legal medicine", "forensic_medicine"),
            ("forensic pathology", "forensic_medicine"),
            ("transfusion medicine", "transfusion_medicine"),
            ("tuberculosis", "phthisiology"),
            ("phthisiatry", "phthisiology"),
            ("traumatology", "traumatology"),
            ("trauma and orthopaedics", "orthopedics"),
            # Russian and Uzbek field names (the pre-2026-09-17 labels and
            # the national nomenclature) resolve like the titles do.
            ("Нейрохирургия", "neurosurgery"),
            ("Травматология", "traumatology"),
            ("Аллергология", "allergology"),
            ("Неонатология", "neonatology"),
            ("Фтизиатрия", "phthisiology"),
            ("Кардиология", "cardiology"),
            ("Терапия", "internal_medicine"),
            ("Neyroxirurgiya", "neurosurgery"),
            ("Travmatologiya", "traumatology"),
            ("Kardiologiya", "cardiology"),
            ("Ogʻriqni davolash", "pain_medicine"),
            ("Og'riqni davolash", "pain_medicine"),
        ],
    )
    def test_common_spelling_resolves(self, raw, key):
        assert parent_specialty(raw) == key, raw

    @pytest.mark.parametrize(
        ("raw", "key"),
        [
            # A discipline still outranks the age-group or organ modifier.
            ("paediatric interventional cardiology", "cardiology"),
            ("paediatric nephrology", "nephrology"),
            ("geriatric psychiatry", "psychiatry"),
            ("forensic psychiatry", "psychiatry"),
            ("vascular neurology", "neurology"),
            ("nuclear cardiology", "cardiology"),
            ("spine surgery", "orthopedics"),
            ("orthopedic trauma", "orthopedics"),
            ("neonatal nephrology", "nephrology"),
            ("allergy and immunology", "immunology"),
            ("infectious diseases", "infectious_disease"),
        ],
    )
    def test_splitting_did_not_steal_a_discipline(self, raw, key):
        assert parent_specialty(raw) == key, raw


class TestStoredClassificationsKeepValidating:
    """Rows written under the 28-key vocabulary must survive a resubmit.

    `validate_subspecialties` requires each subspecialty to resolve to the
    doctor's specialty. The split re-parents some of them ("neurosurgery" was a
    neurology subspecialty, "sports_medicine" an orthopedics one — the latter is
    in test_clinic_doctor_governance.py as a real assignment). Without an
    explicit compatibility rule, a neurologist who re-saved their unchanged
    profile would get 422 unsupported_subspecialty.
    """

    @pytest.mark.parametrize(
        ("specialty", "subs"),
        [
            ("neurology", ["neurosurgery"]),
            ("neurology", ["neurosurgery", "vascular neurology"]),
            ("orthopedics", ["sports_medicine"]),
            ("orthopedics", ["sports medicine", "traumatology"]),
            ("cardiology", ["cardiothoracic surgery"]),
            ("cardiology", ["cardiac surgery", "electrophysiology"]),
            ("cardiology", ["cardiovascular surgery"]),
            ("pulmonology", ["thoracic surgery"]),
            ("immunology", ["allergology"]),
            ("immunology", ["paediatric allergology"]),
            ("pediatrics", ["neonatology"]),
            ("pediatrics", ["paediatric surgery"]),
            ("pediatrics", ["paediatric intensive care"]),
            ("psychiatry", ["child psychiatry"]),
            ("anesthesiology", ["anaesthesia and intensive care"]),
            ("oncology", ["radiation oncology"]),
            ("hematology", ["haematology and transfusion"]),
            ("infectious_disease", ["infectious disease epidemiology"]),
            ("dermatology", ["dermatopathology"]),
            ("pulmonology", ["pulmonary tuberculosis"]),
        ],
    )
    def test_existing_combination_still_validates(self, specialty, subs):
        assert validate_subspecialties(specialty, subs) == subs

    def test_a_re_parented_subspecialty_is_valid_under_its_new_key_too(self):
        assert validate_subspecialties("neurosurgery", ["paediatric neurosurgery"]) == [
            "paediatric neurosurgery"
        ]

    def test_traumatology_and_orthopedics_accept_each_other(self):
        """UZ/RU qualify "травматолог-ортопед": either key may list the other."""
        assert validate_subspecialties("traumatology", ["orthopedics"]) == ["orthopedics"]
        assert validate_subspecialties("orthopedics", ["traumatology"]) == ["traumatology"]

    def test_unrelated_subspecialty_is_still_rejected(self):
        with pytest.raises(ValueError, match="unsupported_subspecialty"):
            validate_subspecialties("radiology", ["electrophysiology"])
        with pytest.raises(ValueError, match="unsupported_subspecialty"):
            validate_subspecialties("neurosurgery", ["hepatology"])
        with pytest.raises(ValueError, match="unsupported_subspecialty"):
            validate_subspecialties("sports_medicine", ["neurosurgery"])


class TestContentIsScopedForANewKey:
    """News and clinical cases for a new key: its own domain, offline."""

    def test_neurosurgery_query_is_neurosurgery_not_neurology_or_rehab(self):
        from app.services.specialty_domains import combined_domain_query, combined_society_terms

        q = combined_domain_query("neurosurgery", [])
        assert '"neurosurgery"' in q and '"neurosurgical procedures"' in q
        assert '"epilepsy"' not in q and '"movement disorders"' not in q
        assert "rehabilitation" not in q.lower()
        socs = combined_society_terms("neurosurgery", [])
        assert "EANS" in socs and "AANS" in socs
        assert "AAN" not in socs

    @pytest.mark.asyncio
    async def test_news_worker_builds_a_neurosurgery_query(self, monkeypatch):
        from app.workers import education_news_worker as worker

        sent: dict = {}

        class _Audit:
            full_query_string = ""

        class _PubMed:
            def __init__(self, *a, **k):
                pass

            async def search(self, **kwargs):
                sent.update(kwargs)
                audit = _Audit()
                audit.full_query_string = kwargs["condition"]
                return [], audit

        from unittest.mock import MagicMock

        monkeypatch.setattr("app.services.rehab.pubmed_service.PubMedService", _PubMed)
        report = await worker.fetch_pubmed_for_doctor(
            db=MagicMock(), doctor_id=1, specialty="neurosurgery", subspecialties=[]
        )
        assert report["error"] is None, report
        assert report["resolved_specialty"] == "neurosurgery"
        assert report["parent_specialty"] == "neurosurgery"
        assert report["domain_terms"] == list(SPECIALTY_DOMAINS["neurosurgery"])
        assert '"EANS"[Title/Abstract]' in sent["condition"]
        assert sent["restrict_to_rehab"] is False
        assert "rehabilitation" not in sent["condition"].lower()
        assert '"epilepsy"' not in sent["condition"]

    @pytest.mark.asyncio
    @pytest.mark.parametrize("raw", ["neurosurgery", "Neurosurgeon", "Нейрохирург"])
    async def test_clinical_cases_are_written_for_the_new_key(self, monkeypatch, raw):
        from app.services import clinical_case_generation_service as mod

        monkeypatch.setattr(mod, "get_llm_router", lambda: object())
        service = mod.ClinicalCaseGenerationService()
        asked: list[str] = []

        async def _one(db, specialty):
            asked.append(specialty)
            return None

        async def _many(db, specialty, count):
            asked.append(specialty)
            return []

        monkeypatch.setattr(service, "generate_case_of_week", _one)
        monkeypatch.setattr(service, "generate_diagnostic_puzzles", _many)
        monkeypatch.setattr(service, "generate_dilemmas", _many)
        await service.generate_weekly_cases(db=None, specialty=raw)
        assert asked == ["neurosurgery"] * 3
