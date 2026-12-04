"""Quantity evidence checks, not a certificate of model translation quality."""
from copy import deepcopy
import pytest

from app.features.plan_generation.application import plan_presentations as p
from app.features.plan_generation.application import numeric_equivalence as n

EN = "Review the second document on day 4."
TEXTS = {"ru": "Проверьте 2-й документ на 4-й день.",
         "uz": "2-hujjatni 4-kuni tekshiring.",
         "uz-cyrl": "2-ҳужжатни 4-куни текширинг."}


def alignment(source, target, value, source_occurrence=0, target_occurrence=0):
    return {"source_span": source, "source_occurrence": source_occurrence,
            "source_value": value, "target_span": target,
            "target_occurrence": target_occurrence, "target_value": value}


def alignments():
    return [alignment("second", "2", "2"), alignment("4", "4", "4")]


def evidence():
    return {EN: {lang: n.bind_evidence(EN, text, lang, alignments()) for lang, text in TEXTS.items()}}


def views(*, proof=True, semantic=True):
    master = p.make_master({"phases": [{"goal": EN, "exercises": []}]})
    return master, p.derive_presentations(master=master, requested="ru", pairs={EN: TEXTS},
        fidelity={EN: {lang: semantic for lang in TEXTS}},
        numeric_evidence=evidence() if proof else {})


def test_natural_ordinals_need_both_numeric_evidence_and_independent_fidelity():
    assert not p.same_numbers(EN, TEXTS["ru"])
    for proof, semantic in ((False, True), (True, False), (False, False)):
        _, result = views(proof=proof, semantic=semantic)
        assert all(result["presentations"][lang]["state"] == "UNVERIFIED" for lang in TEXTS)
    master, result = views()
    for lang in TEXTS:
        row = result["presentations"][lang]
        assert row["state"] == "READY"
        assert p.materialize_presentation(master, row, expected_language=lang)["phases"][0]["goal"] == TEXTS[lang]


@pytest.mark.parametrize("mutation", [
    lambda rows: rows.clear(),
    lambda rows: rows.pop(),
    lambda rows: rows.append(deepcopy(rows[0])),
    lambda rows: rows[0].update(source_span="third"),
    lambda rows: rows[0].update(source_span="econd"),
    # "2-й" for "second" is the ordinal span the proof prompt asks for (wave 7, Fable audit 9): a span holding two
    # numbers is the ambiguous case the validator must refuse.
    lambda rows: rows[0].update(target_span="2-й документ на 4"),
    lambda rows: rows[0].update(source_occurrence=1),
    lambda rows: rows[0].update(target_occurrence=True),
    lambda rows: rows[0].update(target_value="3"),
    lambda rows: rows[0].update(source_value="3", target_value="3"),
    lambda rows: rows[0].update(source_value="NaN", target_value="NaN"),
    lambda rows: rows[0].update(source_value="2,0", target_value="2,0"),
    lambda rows: rows[0].update(source_value="2e0", target_value="2e0"),
    lambda rows: rows[0].update(source_value="2" * 65, target_value="2" * 65),
    lambda rows: rows[0].update(unexpected=True),
])
def test_missing_fabricated_overlapping_or_unequal_span_evidence_is_refused(mutation):
    rows = alignments()
    mutation(rows)
    assert n.bind_evidence(EN, TEXTS["ru"], "ru", rows) is None


@pytest.mark.parametrize("source,target,rows", [
    ("After 5 days", "После 6 дней", [alignment("5", "6", "5")]),
    ("After 5 days", "После 6 дней", [alignment("5", "6", "6")]),
    ("Review second document", "Документ 12", [alignment("second", "2", "2")]),
    ("Review second document", "Документ 2, ещё 9", [alignment("second", "2", "2")]),
    ("Documents 2 and 2", "Документ 2", [alignment("2", "2", "2")]),
])
def test_a_boolean_cannot_excuse_changed_missing_or_partial_digit_tokens(source, target, rows):
    assert not n.numbers_verified(source, target, "ru", n.bind_evidence(source, target, "ru", rows))


@pytest.mark.parametrize("field,value", [
    ("source_sha256", "wrong"), ("target_sha256", "wrong"),
    ("language", "uz"), ("contract", "unknown"), ("alignments", [])])
def test_pair_language_and_contract_are_bound(field, value):
    proof = deepcopy(evidence()[EN]["ru"])
    proof[field] = value
    assert not n.numbers_verified(EN, TEXTS["ru"], "ru", proof)


def test_evidence_is_signed_into_the_presentation_revision_and_rechecked_after_storage():
    import json
    master, result = views()
    row = json.loads(json.dumps(result["presentations"]["ru"]))
    assert p.materialize_presentation(master, row, expected_language="ru")
    row["numeric_evidence_by_path"]["phases.0.goal"]["alignments"][0]["target_value"] = "3"
    with pytest.raises(ValueError, match="revision mismatch"):
        p.materialize_presentation(master, row, expected_language="ru")
    row["revision"] = p.presentation_revision(master["revision"], "ru", row["text_by_path"], row["numeric_evidence_by_path"])
    with pytest.raises(ValueError, match="numeric prose drift"):
        p.materialize_presentation(master, row, expected_language="ru")


def test_unchanged_english_reuses_the_exact_evidence_but_changed_english_does_not():
    master, result = views()
    newer = p.make_master({"phases": [{"goal": EN, "exercises": [], "day_start": 2}]})
    reused = p.invalidate_presentations(newer, result, master)
    assert all(reused["presentations"][lang]["state"] == "READY" for lang in TEXTS)
    changed = p.make_master({"phases": [{"goal": EN.replace("second", "third"), "exercises": []}]})
    stale = p.invalidate_presentations(changed, result, master)
    assert all(stale["presentations"][lang]["state"] == "STALE" for lang in TEXTS)


def test_span_provenance_is_not_a_number_word_dictionary_or_a_semantic_verdict():
    # This explicit limit must never be disguised as deterministic clinical proof.
    source, target = "Review the third document.", "Проверьте 2-й документ."
    proof = n.bind_evidence(source, target, "ru", [alignment("third", "2", "2")])
    assert proof is not None  # interpreting 'third' remains independent model work
    master = p.make_master({"phases": [{"goal": source, "exercises": []}]})
    result = p.derive_presentations(master=master, requested="ru", pairs={source: {"ru": target}},
        fidelity={source: {"ru": False}}, numeric_evidence={source: {"ru": proof}})
    assert result["presentations"]["ru"]["state"] == "UNVERIFIED"


def test_historical_equal_digit_presentations_still_need_no_new_proof():
    assert n.numbers_verified("Review 2 documents on day 4", "На 4-й день проверьте 2 документа", "ru")


@pytest.mark.parametrize("source,target,rows", [
    ("Second document", "2nd document", [alignment("Second", "2", "2")]),
    ("2nd document", "Second document", [alignment("2", "Second", "2")]),
    ("ten mg", "10mg", [alignment("ten", "10", "10")]),
])
def test_complete_numeric_tokens_keep_their_suffix_or_adjacent_unit(source, target, rows):
    assert n.bind_evidence(source, target, "en", rows)


def test_changed_literal_digits_cannot_be_hidden_by_crossing_two_word_digit_alignments():
    source = "Read 3 chapters on the second day."
    target = "Read 2 chapters on the third day."
    rows = [alignment("3", "third", "3"), alignment("second", "2", "2")]
    assert not n.numbers_verified(source, target, "en", n.bind_evidence(source, target, "en", rows))


def test_final_uzbek_orthography_is_bound_before_verification_not_changed_after_it():
    rows = [{"en": EN, "ru": TEXTS["ru"], "uz": "2-hujjatni ko'ring; 4-kuni.", "uz_cyrl": TEXTS["uz-cyrl"]}]
    pairs = p.presentation_text_pairs(rows)
    proofs = {EN: {lang: n.bind_evidence(EN, text, lang, alignments()) for lang, text in pairs[EN].items()}}
    master = p.make_master({"phases": [{"goal": EN, "exercises": []}]})
    result = p.derive_presentations(master=master, requested="uz", pairs=pairs,
        fidelity={EN: {lang: True for lang in TEXTS}}, numeric_evidence=proofs)
    assert result["presentations"]["uz"]["state"] == "READY"
    assert result["presentations"]["uz"]["text_by_path"]["phases.0.goal"] == pairs[EN]["uz"]


@pytest.mark.parametrize("source,target,language", [
    ("Value 1,500.", "Значение 1,500.", "ru"),
    ("Value 1,500.", "Qiymat 1,500.", "uz"),
    ("Value 1,500.", "Қиймат 1,500.", "uz-cyrl"),
    ("Value 1.500.", "Значение 1500.", "ru"),
    ("Document Q67.8.", "Документ Q68.8.", "ru"),
])
def test_known_locale_values_and_embedded_numeric_changes_cannot_silently_pass(source, target, language):
    assert not n.numbers_verified(source, target, language)


def test_a_certificate_cannot_reinterpret_a_native_decimal_as_english_grouping():
    source, target = "Value 1,500.", "Значение 1,500."
    assert n.bind_evidence(source, target, "ru", [alignment("1,500", "1,500", "1500")]) is None


@pytest.mark.parametrize("source,target,language", [
    ("Value 1,500.", "Значение 1 500.", "ru"),
    ("Value 1,500.", "Qiymat 1\u202f500.", "uz"),
    ("Value 1.500.", "Қиймат 1,500.", "uz-cyrl"),
    ("Value 0.5.", "Значение 0,5.", "ru"),
    ("Value 0.5.", "Qiymat 0.5.", "uz"),
    ("Document Q67.8.", "Документ Q67.8.", "ru"),
    ("Versions v1.2.3 and Q01.", "Версии v1.2.3 и Q01.", "ru"),
    ("Range 5-10.", "Диапазон 5–10.", "ru"),
])
def test_unambiguous_locale_notation_and_existing_composite_fragments_keep_their_values(source, target, language):
    assert n.numbers_verified(source, target, language)


def test_a_known_language_boundary_never_falls_back_for_an_unknown_locale():
    assert not n.numbers_verified("Value 2.", "Значение 2.", "xx")
