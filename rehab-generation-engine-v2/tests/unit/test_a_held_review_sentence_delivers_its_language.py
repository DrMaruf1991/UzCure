"""OWNER DECISION 2 (2026-10-16) applies to the doctor-facing review scope too.

STAGING 2026-10-16, build 318bb9d5, job 1dfe435d (uz): the plan body was READY in
all four languages with its unconfirmed sentences held by name, yet approval
refused PRESENTATION_NOT_READY {language: uz, state: UNVERIFIED, scope:
doctor_review}: ONE disclosure translation the verifier did not confirm
(`disclosure.absence_c28c…`, semantic_fidelity_not_verified) closed the whole
Uzbek review. derive_review_presentations was a second statement of "present a
translation only when verified" that never received the hold branch.

One rule for both scopes: a review text that passed every deterministic check but
lacks the verifier's verdict is HELD by name; the language's review is READY and
delivered with that text present and marked (`held_paths`), completion counts it,
the read marks the disclosure `held` (never `verified`), and approval refuses with
PRESENTATION_TEXT_HELD (scope doctor_review) until the doctor attests or edits.
A deterministic failure still closes the review language (unchanged).
"""

from copy import deepcopy

from app.features.plan_generation.application import plan_presentations as p
from app.features.plan_generation.application import presentation_authority as pa
from app.features.plan_generation.application.disclosure_localization import VERIFIED
from app.features.plan_generation.application.generation_completion import generation_completion

EN = "Allergies are not stated in the case; 2 medicines are named."
TEXTS = {"ru": "Аллергии в анамнезе не указаны; названы 2 препарата.",
         "uz": "Anamnezda allergiyalar koʻrsatilmagan; 2 ta dori nomi keltirilgan.",
         "uz-cyrl": "Анамнезда аллергиялар кўрсатилмаган; 2 та дори номи келтирилган."}
REQ = "State the current anticoagulant dose."
REQ_TEXTS = {"ru": "Укажите текущую дозу антикоагулянта.", "uz": "Joriy antikoagulyant dozasini koʻrsating.",
             "uz-cyrl": "Жорий антикоагулянт дозасини кўрсатинг."}
ROWS = [{"disclosure_id": "d0", "text": EN, "verification": VERIFIED, "source_kind": "assessment_missing_fact"}]


def _review(*, reject=lambda english, lang: False, change=None):
    pairs = {EN: dict(TEXTS), REQ: dict(REQ_TEXTS)}
    if change:
        change(pairs)
    fidelity = {english: {lang: not reject(english, lang) for lang in texts} for english, texts in pairs.items()}
    return p.derive_review_presentations(ROWS, pairs, fidelity, requirements=[REQ])


def test_one_unconfirmed_disclosure_is_held_by_name_and_its_review_language_is_delivered():
    review = _review(reject=lambda english, lang: lang == "uz" and english == EN)
    uz = review["languages"]["uz"]
    assert uz["state"] == "READY" and uz["reason"] == p.HELD_SENTENCES_REASON
    assert uz["text_by_disclosure"] == {"d0": TEXTS["uz"]} and uz["text_by_requirement"] == {REQ: REQ_TEXTS["uz"]}
    assert list(uz["held_paths"]) == ["disclosure.d0"]
    held = uz["held_paths"]["disclosure.d0"]
    assert (held["problem"], held["en"], held["text"]) == ("semantic_fidelity_not_verified", EN, TEXTS["uz"])
    assert uz["unverified_detail"] == []
    for lang in ("ru", "uz-cyrl"):
        row = review["languages"][lang]
        assert row["state"] == "READY" and not row.get("held_paths")


def test_an_unconfirmed_requirement_is_held_the_same_way():
    review = _review(reject=lambda english, lang: lang == "ru" and english == REQ)
    ru = review["languages"]["ru"]
    assert ru["state"] == "READY" and list(ru["held_paths"]) == ["requirement.0"]
    assert ru["text_by_requirement"] == {REQ: REQ_TEXTS["ru"]}


def test_a_deterministic_failure_still_closes_the_review_language():
    def wrong_script(pairs):
        pairs[EN]["uz-cyrl"] = TEXTS["uz"]  # Latin text offered as Uzbek Cyrillic
    review = _review(change=wrong_script)
    row = review["languages"]["uz-cyrl"]
    assert row["state"] == "UNVERIFIED" and "held_paths" not in row
    assert [d["problem"] for d in row["unverified_detail"]] == ["presentation_script_mismatch"]
    assert "d0" not in row["text_by_disclosure"]


PHASES = [{"goal": "Walk 20 metres with the frame twice a day.", "exercises": []}]


def _result(review, requested="uz"):
    master = {"revision": "r1", "plan": {"phases": deepcopy(PHASES)}}
    views = {"master_revision": "r1", "requested_language": requested, "review": review,
             "presentations": {lang: {"state": "READY", "text_by_path": {}, "revision": "r1"} for lang in p.LANGUAGES}}
    provenance = [{"disclosure_id": "d0", "source_kind": "assessment_missing_fact", "text": EN,
                   "source_text": EN, "verification": "verified"}]
    return {"__meta": {"artifact": {"clinical_master": master, "plan_presentations": views,
                                    "disclosure_provenance": deepcopy(provenance)},
                       "safety": {"disclosure_provenance": deepcopy(provenance)}},
            "phases": deepcopy(PHASES)}


def test_a_held_review_sentence_is_a_text_held_blocker_not_a_not_ready_one(monkeypatch):
    monkeypatch.setattr(pa, "materialize_presentation", lambda master, row, expected_language: {})
    review = _review(reject=lambda english, lang: lang == "uz" and english == EN)
    result = _result(review, requested="uz")
    assert pa.presentation_blocker(result) is None
    # The path names its scope (`disclosure.<id>` / `requirement.<n>`); the blocker's shape is the body's.
    assert pa.held_sentences_blocker(result) == {"language": "uz", "paths": ["disclosure.d0"]}
    # Another language's held review text never holds the release (its review is withheld at read).
    other = _result(_review(reject=lambda english, lang: lang == "ru" and english == EN), requested="uz")
    assert pa.presentation_blocker(other) is None and pa.held_sentences_blocker(other) is None
    # A closed review language is still PRESENTATION_NOT_READY (unchanged).
    closed = _result(_review(change=lambda pairs: pairs[EN].__setitem__("uz", TEXTS["uz-cyrl"])), requested="uz")
    assert pa.presentation_blocker(closed) == {"language": "uz", "state": "UNVERIFIED", "scope": "doctor_review"}


def test_the_read_marks_a_held_disclosure_held_never_verified():
    review = _review(reject=lambda english, lang: lang == "uz" and english == EN)
    projected = p.project_review(_result(review), review, "uz")["__meta"]
    rows = projected["artifact"]["disclosure_provenance"]
    assert [(r["text"], r["verification"]) for r in rows] == [(TEXTS["uz"], "held")]
    assert [(r["text"], r["verification"]) for r in projected["safety"]["disclosure_provenance"]] == [(TEXTS["uz"], "held")]
    ru = p.project_review(_result(review), review, "ru")["__meta"]["artifact"]["disclosure_provenance"]
    assert [(r["text"], r["verification"]) for r in ru] == [(TEXTS["ru"], "verified")]


def test_completion_counts_a_held_review_sentence_and_is_never_complete_while_one_is_held(monkeypatch):
    from app.features.plan_generation.application import generation_completion as gc
    monkeypatch.setattr(gc, "materialize_presentation", lambda master, row, expected_language: {})
    review = _review(reject=lambda english, lang: lang == "uz" and english == EN)
    completion = generation_completion(_result(review))
    assert completion["locale_states"]["uz"] == "READY"
    assert completion["held_sentences"] == {"uz": 1}
    assert completion["state"] == "incomplete" and "uz:text_held:1" in completion["reasons"]
    assert generation_completion(_result(_review()))["state"] == "complete"
