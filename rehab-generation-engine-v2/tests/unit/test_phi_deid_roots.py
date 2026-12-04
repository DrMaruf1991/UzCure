"""Root-cause regression tests for the de-identifier (register DA-1, DA-2, DA-3, DA-4).

Each test names the root it proves. Direction 1: identifiers never leave.
Direction 2: clinical content (doses, lab series, score timelines, medicine
names, demographics) is never erased.
"""

from app.core.phi_deid import deidentify


# ── DA-3 root A: name-field labels in every supported language ──────────────

def test_russian_name_field_labels_are_redacted():
    out = deidentify("Фамилия: Иванов\nИмя: Иван\nОтчество: Иванович\nДиагноз: инсульт")
    for name in ("Иванов", "Иван\n", "Иванович"):
        assert name not in out
    assert "Диагноз: инсульт" in out


def test_uzbek_name_field_labels_are_redacted():
    out = deidentify("Familiya: Karimov\nIsm: Alisher\nSharifi: Bahodirovich\nTashxis: insult")
    for name in ("Karimov", "Alisher", "Bahodirovich"):
        assert name not in out
    assert "Tashxis: insult" in out
    out_cyr = deidentify("Фамилияси: Каримов\nИсм: Алишер\nШарифи: Баҳодирович")
    for name in ("Каримов", "Алишер", "Баҳодирович"):
        assert name not in out_cyr


def test_fio_style_and_english_field_labels_are_redacted():
    for text, name in (
        ("F.I.Sh.: Karimov Alisher", "Karimov"),
        ("Ф.И.Ш.: Каримов Алишер", "Каримов"),
        ("Surname: Smith", "Smith"),
        ("First name: John", "John"),
        ("Last name: Smith", "Smith"),
    ):
        assert name not in deidentify(text), text


# ── DA-2 root: "<word> name:" is not a person-name field ────────────────────

def test_medicine_and_exercise_name_fields_survive():
    for text in (
        "Drug name: Baclofen 10 mg three times daily",
        "Exercise name: Sit-to-stand, 3 sets of 10",
        "Brand name: Lyrica 75 mg",
    ):
        assert deidentify(text) == text, text


# ── DA-3 root B: the patient's own known identity, labelled or not ──────────

def test_known_patient_name_is_redacted_without_a_label_in_russian():
    out = deidentify(
        "Пациент Иванов Иван Иванович, 54 лет, жалуется на слабость. Иванову рекомендовано.",
        known_identifiers=["Иванов Иван Иванович"],
    )
    for name in ("Иванов", "Иван ", "Иванович", "Иванову"):
        assert name not in out
    assert "54 лет" in out and "жалуется на слабость" in out and "рекомендовано" in out


def test_known_patient_name_is_redacted_across_scripts_in_uzbek():
    latin_record = ["Karimov Alisher"]
    out = deidentify("Bemor Karimov Alisher, 54 yosh, tizza og'rig'i", known_identifiers=latin_record)
    assert "Karimov" not in out and "Alisher" not in out
    assert "54 yosh" in out and "tizza" in out
    out_cyr = deidentify("Бемор Каримов Алишер, 54 ёш", known_identifiers=latin_record)
    assert "Каримов" not in out_cyr and "Алишер" not in out_cyr
    assert "54 ёш" in out_cyr
    out_reverse = deidentify("Patient Karimov Alisher reports pain", known_identifiers=["Каримов Алишер"])
    assert "Karimov" not in out_reverse and "Alisher" not in out_reverse


def test_known_identity_does_not_erase_words_that_only_share_a_prefix():
    out = deidentify("Lives in Ivanovka village; Ivan is his son", known_identifiers=["Ivan"])
    assert "Ivanovka" in out
    assert "Ivan is" not in out


def test_known_identity_redaction_is_recorded():
    redactions: list[dict] = []
    deidentify("Patient Karimov Alisher", known_identifiers=["Karimov Alisher"], redactions=redactions)
    assert any(r.get("reason") == "known_patient_identifier" for r in redactions)


# ── English demographics are kept, the name is not ──────────────────────────

def test_english_age_without_old_is_preserved():
    out = deidentify("Patient: John Smith, 54 years")
    assert "John" not in out and "Smith" not in out
    assert "54 years" in out


# ── DA-1 root: clinical number sequences are not identifiers ────────────────

def test_dose_ranges_lab_series_and_score_timelines_survive():
    for text in (
        "Metformin 1000-2000 mg twice daily",
        "Hb 128 132 135 g/L",
        "INR 2.1, 2.4, 2.6",
        "Creatinine 88 92 95 mkmol/L",
        "Глюкоза 6,1 7,2 8,4 ммоль/л",
    ):
        assert deidentify(text, keep_dates=True) == text, text
    timeline = "Barthel 45 (2025-03) -> 60 (2025-09)"
    assert deidentify(timeline, keep_dates=True) == timeline


def test_phone_numbers_and_record_numbers_are_still_redacted_whole():
    for text, digits in (
        ("call +998 90 123 45 67 anytime", "1234567"),
        ("tel 90-123-45-67", "1234567"),
        ("record 1234567 in system", "1234567"),
        ("MRN 1234-567 admitted", "567"),
        ("№ истории болезни: 45213", "45213"),
        ("Kasallik tarixi №: 45213", "45213"),
    ):
        out = deidentify(text)
        assert digits not in out.replace(" ", "").replace("-", ""), (text, out)


def test_identifier_redactions_are_recorded():
    redactions: list[dict] = []
    deidentify("call +998 90 123 45 67", redactions=redactions)
    assert any(r.get("reason") == "identifier" for r in redactions)
