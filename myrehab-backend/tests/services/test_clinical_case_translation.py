"""The validator is the safety-critical part, so it is tested hardest.

A clinical case is not prose. `content` carries the option list the UI indexes
into and the `correct_answer` the completion endpoint grades against. A
"translation" that renames a key, drops an option or localises the answer key
does not merely look wrong — it marks a doctor's correct answer as wrong.

So every test here is written from the question "what would this let through?"
rather than "does the happy path work?".
"""

import json

import pytest

from app.services.clinical_case_translation import (
    preserved_values_intact,
    same_shape,
    validate_translation,
)

PUZZLE = {
    "modality": "ECG",
    "clinical_context": "A 58-year-old male with hypertension and chest pain.",
    "question": "Which pattern is shown?",
    "options": [
        {"label": "A", "text": "Anterior STEMI"},
        {"label": "B", "text": "Pericarditis"},
        {"label": "C", "text": "Early repolarisation"},
        {"label": "D", "text": "LBBB"},
    ],
    "correct_answer": "B",
    "explanation": "Diffuse concave ST elevation with PR depression.",
    "difficulty_score": 3,
    "is_teaching_case": True,
    "reference_url": "https://example.org/ecg",
    "supplementary": None,
}


def _translated(**overrides):
    """A structurally valid Uzbek translation, mutated by the caller."""
    out = {
        "modality": "EKG",
        "clinical_context": "58 yoshli erkak, gipertenziya va ko'krak og'rig'i.",
        "question": "Qaysi ko'rinish tasvirlangan?",
        "options": [
            {"label": "A", "text": "Oldingi STEMI"},
            {"label": "B", "text": "Perikardit"},
            {"label": "C", "text": "Erta repolarizatsiya"},
            {"label": "D", "text": "LBBB"},
        ],
        "correct_answer": "B",
        "explanation": "Diffuz konkav ST ko'tarilishi va PR depressiyasi.",
        "difficulty_score": 3,
        "is_teaching_case": True,
        "reference_url": "https://example.org/ecg",
        "supplementary": None,
    }
    out.update(overrides)
    return out


class TestAcceptsAGenuineTranslation:
    def test_valid_translation_passes_both_gates(self):
        ok, why = validate_translation(PUZZLE, _translated())
        assert ok, why

    def test_nested_strings_may_differ_freely(self):
        t = _translated(clinical_context="Butunlay boshqa matn, lekin string.")
        assert validate_translation(PUZZLE, t)[0]


class TestRejectsShapeDamage:
    def test_missing_key_is_rejected(self):
        t = _translated()
        del t["explanation"]
        ok, why = validate_translation(PUZZLE, t)
        assert not ok and "missing key" in why, why

    def test_added_key_is_rejected(self):
        ok, why = validate_translation(PUZZLE, _translated(extra_field="surprise"))
        assert not ok and "unexpected key" in why, why

    def test_dropped_option_is_rejected(self):
        """The UI indexes into options; a 3-item list silently breaks option D."""
        t = _translated()
        t["options"] = t["options"][:3]
        ok, why = validate_translation(PUZZLE, t)
        assert not ok and "list length" in why, why

    def test_list_turned_into_string_is_rejected(self):
        ok, why = validate_translation(PUZZLE, _translated(options="A, B, C, D"))
        assert not ok and "expected list" in why, why

    def test_object_turned_into_string_is_rejected(self):
        t = _translated()
        t["options"] = ["A", "B", "C", "D"]  # objects flattened to strings
        ok, why = validate_translation(PUZZLE, t)
        assert not ok and "expected object" in why, why

    def test_number_turned_into_string_is_rejected(self):
        ok, why = validate_translation(PUZZLE, _translated(difficulty_score="3"))
        assert not ok, why

    def test_bool_is_not_satisfied_by_an_int(self):
        """bool is a subclass of int; a naive check would accept 1 for True."""
        ok, why = validate_translation(PUZZLE, _translated(is_teaching_case=1))
        assert not ok and "expected bool" in why, why

    def test_null_must_stay_null(self):
        ok, _ = validate_translation(PUZZLE, _translated(supplementary="something"))
        assert not ok

    def test_non_dict_candidate_is_rejected(self):
        assert not validate_translation(PUZZLE, None)[0]
        assert not validate_translation(PUZZLE, "a string")[0]
        assert not validate_translation(PUZZLE, [])[0]

    def test_the_reason_names_the_path(self):
        t = _translated()
        t["options"][2]["text"] = 42
        ok, why = validate_translation(PUZZLE, t)
        assert not ok
        assert "options[2].text" in why, why


class TestRejectsRegradingTheDoctor:
    """The failure mode that matters most: a localised answer key."""

    def test_translated_answer_key_is_rejected(self):
        ok, why = validate_translation(PUZZLE, _translated(correct_answer="Б"))
        assert not ok and "correct_answer" in why, why

    def test_changed_answer_key_is_rejected(self):
        ok, why = validate_translation(PUZZLE, _translated(correct_answer="C"))
        assert not ok and "correct_answer" in why, why

    def test_identifier_fields_must_survive_verbatim(self):
        ok, why = validate_translation(
            PUZZLE, _translated(reference_url="https://example.org/ekg-uz")
        )
        assert not ok and "reference_url" in why, why

    def test_preserved_check_walks_into_lists(self):
        src = {"items": [{"id": "x", "text": "hello"}]}
        bad = {"items": [{"id": "y", "text": "salom"}]}
        ok, why = preserved_values_intact(src, bad)
        assert not ok and "id" in why


class TestShapeHelperDirectly:
    @pytest.mark.parametrize(
        "src,cand",
        [
            ({}, {}),
            ({"a": "x"}, {"a": "y"}),
            ([], []),
            ([1, 2], [3, 4]),
            (None, None),
            (True, False),
            (1.5, 2.0),
        ],
    )
    def test_equivalent_shapes_pass(self, src, cand):
        assert same_shape(src, cand)[0]

    @pytest.mark.parametrize(
        "src,cand",
        [
            ({"a": 1}, {}),
            ([1], [1, 2]),
            ("s", 1),
            (1, "s"),
            (None, 0),
            (True, 1),
        ],
    )
    def test_divergent_shapes_fail(self, src, cand):
        assert not same_shape(src, cand)[0]


class TestPerLanguageIsolation:
    """One language per LLM call — and one failure must not cost the other.

    The first implementation asked for uz AND ru in a single response, which
    meant emitting the whole clinical content object twice. Against production
    that truncated mid-JSON and came back `llm_error:JSONDecodeError`, losing
    BOTH languages to one oversized reply.
    """

    @pytest.mark.asyncio
    async def test_uz_survives_a_broken_ru_response(self, monkeypatch):
        import app.services.clinical_case_translation as mod

        # NOTE: correct_answer must be copied verbatim. An earlier version of
        # this fixture mapped EVERY string to "tarjima", and the validator
        # rejected it — correctly, because that is precisely the mutation that
        # would re-grade a doctor's answer.
        good = {
            "title_uz": "EKG talqini",
            "content_uz": {
                "question": "Qaysi koʻrinish?",
                "correct_answer": "B",
                "explanation": "Chunki.",
            },
        }

        class _Resp:
            def __init__(self, text):
                self.text = text

        calls = []

        class _Router:
            async def generate_subtask(self, prompt, **kw):
                # the prompt must name exactly one target language
                lang = "uz" if '"title_uz"' in prompt else "ru"
                calls.append(lang)
                return _Resp(json.dumps(good) if lang == "uz" else "{ truncated mid-jso")

        monkeypatch.setattr(mod, "get_llm_router", lambda: _Router(), raising=False)
        import app.services.llm_router as lr

        monkeypatch.setattr(lr, "get_llm_router", lambda: _Router())

        out = await mod.translate_clinical_case("ECG Interpretation", SMALL, "general", "puzzle")
        assert calls == ["uz", "ru"], calls
        assert out["title_uz"] == "EKG talqini"  # uz kept
        assert out["title_ru"] is None  # ru dropped
        assert "ru:json_error" in (out["rejected_reason"] or "")

    @pytest.mark.asyncio
    async def test_unparseable_reason_carries_a_diagnostic_head(self, monkeypatch):
        """The production failure was a dead end without the response prefix."""
        import app.services.clinical_case_translation as mod
        import app.services.llm_router as lr

        class _Resp:
            text = "Sure! Here is the translation you asked for:"

        class _Router:
            async def generate_subtask(self, prompt, **kw):
                return _Resp()

        monkeypatch.setattr(lr, "get_llm_router", lambda: _Router())
        out = await mod.translate_clinical_case("T", SMALL, "general", "puzzle")
        assert out["title_uz"] is None and out["title_ru"] is None
        assert "head=" in out["rejected_reason"]
        assert "Sure!" in out["rejected_reason"]


SMALL = {"question": "Which pattern?", "correct_answer": "B", "explanation": "Because."}


class TestSkipsContentThatIsAlreadyLocalised:
    """Live production cases already carried their own translations.

    Every one of the nine production cases had `clinical_context_uz`,
    `question_ru`, `options_uz`, `explanation_ru` populated inside `content` —
    written at generation time and never displayed. Re-translating the blob was
    wasted money AND the cause of the `uz:shape: missing key(s)` rejections: a
    faithful translation of a source that already contains `_ru`/`_uz` keys can
    never match the source's shape.
    """

    from app.services.clinical_case_translation import _content_is_already_localised as _detect

    LIVE_SHAPE = {
        "modality": "ECG",
        "clinical_context": "A 58-year-old male...",
        "clinical_context_ru": "Мужчина 58 лет...",
        "clinical_context_uz": "58 yoshli erkak...",
        "question": "Which artery?",
        "question_ru": "Какая артерия?",
        "question_uz": "Qaysi arteriya?",
        "correct_answer": "B",
    }

    def test_detects_the_real_production_shape(self):
        assert TestSkipsContentThatIsAlreadyLocalised._detect(self.LIVE_SHAPE)

    def test_plain_english_content_is_not_mistaken_for_localised(self):
        assert not TestSkipsContentThatIsAlreadyLocalised._detect(
            {"question": "Which artery?", "correct_answer": "B"}
        )

    def test_a_suffixed_key_without_its_base_does_not_count(self):
        # `notes_uz` with no `notes` is not evidence of a localised blob
        assert not TestSkipsContentThatIsAlreadyLocalised._detect({"notes_uz": "..."})

    def test_non_dict_is_safe(self):
        assert not TestSkipsContentThatIsAlreadyLocalised._detect(None)
        assert not TestSkipsContentThatIsAlreadyLocalised._detect("x")

    @pytest.mark.asyncio
    async def test_localised_content_asks_for_the_title_only(self, monkeypatch):
        import app.services.clinical_case_translation as mod
        import app.services.llm_router as lr

        prompts = []

        class _Resp:
            def __init__(self, t):
                self.text = t

        class _Router:
            async def generate_subtask(self, prompt, **kw):
                prompts.append(prompt)
                lang = "uz" if "Uzbek" in prompt else "ru"
                return _Resp(json.dumps({f"title_{lang}": f"translated-{lang}"}))

        monkeypatch.setattr(lr, "get_llm_router", lambda: _Router())
        out = await mod.translate_clinical_case(
            "ECG Interpretation", self.LIVE_SHAPE, "cardiology", "diagnostic_puzzle"
        )

        assert out["title_uz"] == "translated-uz"
        assert out["title_ru"] == "translated-ru"
        # content is NOT re-translated, and NOT rejected
        assert out["content_uz"] is None and out["content_ru"] is None
        assert out["rejected_reason"] is None
        assert out.get("content_note") == "content_already_localised"
        # and the prompt never carried the content blob
        for p in prompts:
            assert "clinical_context_uz" not in p
            assert "ONLY this clinical case title" in p
