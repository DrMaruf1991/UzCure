from app.scripts.import_exercise_registry_csv import row_to_values


def test_registry_csv_import_embeds_all_four_reviewed_name_locales():
    values = row_to_values(
        {
            "ExerciseID": "TEST_001",
            "CanonicalName": "Single Leg Balance",
            "NameEN": "Single Leg Balance",
            "NameRU": "Баланс на одной ноге",
            "NameUZ": "Bir oyoqda muvozanat",
            "NameUZCyrl": "Бир оёқда мувозанат",
            "Specialty": "msk",
        }
    )

    names = values["display_name"]
    assert names["en"] == "Single Leg Balance"
    assert names["ru"] == "Баланс на одной ноге"
    assert names["uz-Latn"] == "Bir oyoqda muvozanat"
    assert names["uz-Cyrl"] == "Бир оёқда мувозанат"
