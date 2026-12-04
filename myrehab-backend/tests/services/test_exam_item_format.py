"""A malformed exam item is unmarkable, and unmarkable is worse than absent.

The cases read like teaching notes: a paragraph, a question, four options, one
explanation. A physician sitting USMLE Step 2/3 or MRCP Part 1/2 expects a
specific item structure, and the difference is not cosmetic — five homogeneous
options and a rationale for EVERY distractor are what make the item teach.

The model is asked for that shape. It is not trusted to deliver it, so these
tests pin the validator that checks it: an item that reaches a doctor with four
options, a missing rationale, or an answer key that is not among its own
options cannot be marked at all.
"""

import pytest

from app.services.exam_item_format import (
    LEAD_IN_STEMS,
    OPTION_KEYS,
    exam_style_block,
    validate_exam_item,
)


def _item(**overrides):
    """A well-formed USMLE-style item."""
    item = {
        "vignette": (
            "A 58-year-old man presents with 45 minutes of crushing central chest pain "
            "radiating to the left arm. He has hypertension and type 2 diabetes and takes "
            "amlodipine and metformin. Pulse 96/min, BP 148/92 mmHg, SpO2 96% on air. "
            "Troponin T 340 ng/L (<14). Creatinine 96 micromol/L (60-110)."
        ),
        "lead_in": "Which of the following is the MOST likely diagnosis?",
        "options": {
            "A": "Anterior ST-elevation myocardial infarction",
            "B": "Inferior ST-elevation myocardial infarction",
            "C": "Acute pericarditis",
            "D": "Aortic dissection",
            "E": "Pulmonary embolism",
        },
        "correct_answer": "B",
        "option_rationales": {
            "A": "Would show ST elevation in V1-V4; this ECG shows II, III, aVF.",
            "B": "Correct: inferior leads with reciprocal change in I and aVL.",
            "C": "Would show diffuse concave elevation with PR depression.",
            "D": "Would suggest inter-arm BP difference and mediastinal widening.",
            "E": "Would present with pleuritic pain and hypoxia, not this ECG.",
        },
        "explanation": "ST elevation in II, III and aVF with reciprocal depression indicates RCA occlusion.",
        "evidence_source": "2023 ESC Guidelines for Acute Coronary Syndromes",
        "high_yield_pearl": "Reciprocal change in I and aVL localises an inferior STEMI.",
        "subspecialty_topic": "acute coronary syndromes",
        "references": ["2023 ESC ACS Guidelines"],
    }
    item.update(overrides)
    return item


class TestAcceptsAWellFormedItem:
    def test_the_canonical_item_passes(self):
        ok, problems = validate_exam_item(_item())
        assert ok, problems

    @pytest.mark.parametrize("stem", LEAD_IN_STEMS)
    def test_every_permitted_lead_in_is_accepted(self, stem):
        ok, problems = validate_exam_item(_item(lead_in=stem))
        assert ok, problems


class TestRejectsUnmarkableItems:
    def test_four_options_is_rejected(self):
        """Four is a teaching quiz. Five is the exam standard."""
        opts = _item()["options"]
        del opts["E"]
        rat = _item()["option_rationales"]
        del rat["E"]
        ok, problems = validate_exam_item(_item(options=opts, option_rationales=rat))
        assert not ok
        assert any("exactly A-E" in p for p in problems), problems

    def test_six_options_is_rejected(self):
        opts = {**_item()["options"], "F": "Something else"}
        ok, problems = validate_exam_item(_item(options=opts))
        assert not ok

    def test_answer_key_outside_the_options_is_rejected(self):
        ok, problems = validate_exam_item(_item(correct_answer="F"))
        assert not ok
        assert any("correct_answer" in p for p in problems), problems

    def test_missing_answer_key_is_rejected(self):
        ok, problems = validate_exam_item(_item(correct_answer=None))
        assert not ok

    def test_a_distractor_without_a_rationale_is_rejected(self):
        """The rationale is the part that teaches; without it the item is a quiz."""
        rat = {**_item()["option_rationales"], "D": "  "}
        ok, problems = validate_exam_item(_item(option_rationales=rat))
        assert not ok
        assert any("rationale" in p for p in problems), problems

    def test_missing_rationales_entirely_is_rejected(self):
        ok, problems = validate_exam_item(_item(option_rationales=None))
        assert not ok

    def test_an_empty_option_is_rejected(self):
        opts = {**_item()["options"], "C": ""}
        ok, problems = validate_exam_item(_item(options=opts))
        assert not ok
        assert any("empty option" in p for p in problems), problems

    @pytest.mark.parametrize("field", ["vignette", "lead_in", "explanation"])
    def test_empty_core_fields_are_rejected(self, field):
        ok, problems = validate_exam_item(_item(**{field: "   "}))
        assert not ok
        assert any(field in p for p in problems), problems

    def test_a_non_exam_lead_in_is_rejected(self):
        """ "What do you think?" is not an item and cannot be marked."""
        ok, problems = validate_exam_item(_item(lead_in="What do you think about this patient?"))
        assert not ok
        assert any("single-best-answer" in p for p in problems), problems

    def test_an_item_without_named_evidence_is_rejected(self):
        ok, problems = validate_exam_item(_item(evidence_source=""))
        assert not ok
        assert any("evidence_source" in p for p in problems), problems

    def test_a_non_object_content_is_rejected(self):
        for junk in (None, "text", [], 5):
            ok, _ = validate_exam_item(junk)
            assert not ok, junk

    def test_problems_are_reported_together_not_one_at_a_time(self):
        ok, problems = validate_exam_item({"options": {}, "correct_answer": "Z"})
        assert not ok
        assert len(problems) >= 4, problems


class TestTheStyleBlock:
    def test_names_both_examinations(self):
        block = exam_style_block()
        assert "USMLE" in block and "MRCP" in block

    def test_demands_units_and_reference_ranges(self):
        block = exam_style_block()
        assert "UNITS" in block and "REFERENCE RANGES" in block

    def test_demands_five_options(self):
        assert "EXACTLY five" in exam_style_block()

    def test_lists_every_permitted_lead_in(self):
        block = exam_style_block()
        for stem in LEAD_IN_STEMS:
            assert stem in block, stem

    def test_forbids_all_of_the_above(self):
        block = exam_style_block().lower()
        assert "all of the above" in block  # named in order to be banned
        assert "no " in block

    def test_option_keys_are_the_five_exam_letters(self):
        assert OPTION_KEYS == ("A", "B", "C", "D", "E")


class TestGenerationTargetsRealSpecialties:
    """Every case in production carried specialty="general".

    Not a data accident: `doctor_clinical_case_generation_job` called
    `generate_weekly_cases(db)` with NO specialty argument, so the service
    default ("general") was used for every run. A cardiologist was shown
    general-medicine items because nothing ever asked for cardiology ones.
    """

    def test_the_job_accepts_a_specialty(self):
        import inspect

        from app.services.notification_jobs import doctor_clinical_case_generation_job

        params = inspect.signature(doctor_clinical_case_generation_job).parameters
        assert "specialty" in params, "cannot target a specialty, so cannot be verified live"
        assert params["specialty"].default is None

    def test_the_job_no_longer_calls_the_service_without_a_specialty(self):
        import inspect

        import app.services.notification_jobs as nj

        src = inspect.getsource(nj.doctor_clinical_case_generation_job)
        assert "generate_weekly_cases(db)" not in src, (
            "calling generate_weekly_cases(db) with no specialty is what made every "
            "production case 'general'"
        )
        assert "specialty=target" in src

    def test_the_roster_reads_doctors_not_a_hardcoded_list(self):
        import inspect

        import app.services.notification_jobs as nj

        src = inspect.getsource(nj._specialties_in_use)
        assert "Doctor.specialty" in src
        assert "DoctorEBPreferences" in src
        assert "subspecialties" in src

    def test_general_remains_a_floor_so_a_new_clinic_is_not_empty(self):
        import inspect

        import app.services.notification_jobs as nj

        assert 'setdefault("general"' in inspect.getsource(nj._specialties_in_use)


class TestTheJobCallsMethodsThatExist:
    """The Wednesday puzzle-refresh cron never worked. Not once.

    `doctor_clinical_case_generation_job(mode="puzzles")` called
    `service.generate_fresh_puzzles(...)`. No such method exists — the class
    defines `generate_diagnostic_puzzles`. Every run raised AttributeError for
    every specialty, and the handler swallowed it into a log line, so the cron
    reported nothing and produced nothing since the day it was written.

    Production stated it itself once the job was made to report failures:

        {"specialty": "cardiology", "error": "AttributeError",
         "detail": "'ClinicalCaseGenerationService' object has no attribute
                    'generate_fresh_puzzles'"}

    A name typo is not worth a test. A CALL THE OBJECT CANNOT ANSWER is, and
    only an integration-shaped check catches it, because the call site is
    inside an `except Exception` that made it invisible.
    """

    def test_every_service_method_the_job_calls_actually_exists(self):
        import inspect
        import re

        import app.services.notification_jobs as nj
        from app.services.clinical_case_generation_service import (
            ClinicalCaseGenerationService,
        )

        src = inspect.getsource(nj.doctor_clinical_case_generation_job)
        called = set(re.findall(r"service\.(\w+)\(", src))
        assert called, "expected the job to call the generation service"
        missing = [m for m in called if not hasattr(ClinicalCaseGenerationService, m)]
        assert not missing, (
            f"the job calls {missing} on ClinicalCaseGenerationService, which does not "
            "define them; every run raises AttributeError into a swallowed except"
        )

    def test_the_dead_method_name_is_gone(self):
        import inspect

        import app.services.notification_jobs as nj

        assert "generate_fresh_puzzles" not in inspect.getsource(nj)

    def test_failures_are_reported_with_a_reason(self):
        """`errors: 1` alone cost a deploy cycle to diagnose."""
        import inspect

        import app.services.notification_jobs as nj

        src = inspect.getsource(nj.doctor_clinical_case_generation_job)
        assert "failures" in src
        assert "type(e).__name__" in src


class TestIdempotencyIsPerSpecialty:
    """The first specialty to fill a week's quota blocked every other one.

    `generate_diagnostic_puzzles` counted existing puzzles for the week WITHOUT
    filtering by specialty, so a cardiology request returned created=0 because
    nine GENERAL puzzles already existed for 2026-W31. Same class as the job
    that never passed a specialty at all: the specialty was simply not part of
    the question being asked.
    """

    def test_the_existing_count_filters_on_specialty(self):
        import inspect

        from app.services.clinical_case_generation_service import (
            ClinicalCaseGenerationService,
        )

        src = inspect.getsource(ClinicalCaseGenerationService.generate_diagnostic_puzzles)
        assert "DoctorClinicalCase.specialty == specialty" in src, (
            "the idempotency count ignores specialty, so one specialty's cases "
            "suppress every other specialty's for that week"
        )

    def test_an_unparseable_reply_is_no_longer_silent(self):
        """`continue` with no log made a parse failure look like 'nothing to do'."""
        import inspect

        from app.services.clinical_case_generation_service import (
            ClinicalCaseGenerationService,
        )

        src = inspect.getsource(ClinicalCaseGenerationService.generate_diagnostic_puzzles)
        i = src.index("if not data:")
        window = src[i : i + 500]
        assert "logger.warning" in window, (
            "an unparseable model reply must say so; otherwise created=0 errors=0 "
            "means both 'already had enough' and 'every attempt failed'"
        )


class TestPerItemFailuresReachTheCaller:
    """`created=0, errors=0` meant two opposite things and named neither.

    Per-item failures happened INSIDE generate_diagnostic_puzzles' loop, were
    logged, and never left the function. The job could only see the return
    value, so "every item failed" and "nothing to do" were byte-identical from
    outside — which cost two deploy cycles to distinguish.
    """

    def test_the_service_exposes_its_per_item_problems(self):
        from app.services.clinical_case_generation_service import (
            ClinicalCaseGenerationService,
        )

        svc = ClinicalCaseGenerationService.__new__(ClinicalCaseGenerationService)
        assert hasattr(ClinicalCaseGenerationService, "__init__")
        import inspect

        src = inspect.getsource(ClinicalCaseGenerationService.__init__)
        assert "last_run_problems" in src, "the caller has no way to see per-item failures"

    def test_both_inner_failure_paths_record_a_reason(self):
        import inspect

        from app.services.clinical_case_generation_service import (
            ClinicalCaseGenerationService,
        )

        src = inspect.getsource(ClinicalCaseGenerationService.generate_diagnostic_puzzles)
        assert src.count("last_run_problems.append") >= 2, (
            "both the unparseable-reply path and the exception path must record why"
        )
        assert "unparseable_reply" in src

    def test_the_problem_list_is_reset_per_run(self):
        import inspect

        from app.services.clinical_case_generation_service import (
            ClinicalCaseGenerationService,
        )

        src = inspect.getsource(ClinicalCaseGenerationService.generate_diagnostic_puzzles)
        assert "self.last_run_problems = []" in src, "stale problems would be re-reported"

    def test_the_job_forwards_them_into_failures(self):
        import inspect

        import app.services.notification_jobs as nj

        src = inspect.getsource(nj.doctor_clinical_case_generation_job)
        assert "last_run_problems" in src
        assert "failures.append" in src


class TestTheOutputBudgetFitsTheFormatRequested:
    """The exam format tripled the output; the ceiling did not move.

    Production named it exactly:
        {"reason": "unparseable_reply",
         "head": "{ \\"title\\": \\"Acute Chest Pain with ST Changes...\\""}

    Valid JSON that simply stops. 3072 tokens was sized for one paragraph,
    a question, four options and one explanation. The USMLE/MRCP item asks for
    a vignette, a lead-in, FIVE options and FIVE per-option rationales — each
    in THREE languages — plus explanation, pearl and evidence, in one object.
    """

    def test_no_generator_still_uses_the_old_ceiling(self):
        import inspect

        import app.services.clinical_case_generation_service as mod

        src = inspect.getsource(mod)
        assert "max_tokens=3072" not in src, "3072 truncates the trilingual five-option item"
        assert "max_tokens=4096" not in src

    def test_all_three_generators_share_one_budget(self):
        import inspect

        import app.services.clinical_case_generation_service as mod

        src = inspect.getsource(mod)
        assert src.count("max_tokens=CASE_ITEM_MAX_TOKENS") == 3, (
            "each generator must use the shared budget, or one drifts and truncates"
        )

    def test_the_budget_is_large_enough_for_three_languages(self):
        from app.services.clinical_case_generation_service import CASE_ITEM_MAX_TOKENS

        assert CASE_ITEM_MAX_TOKENS >= 12000, (
            "a vignette + 5 options + 5 rationales in 3 languages does not fit below this"
        )

    def test_truncation_is_named_separately_from_malformed(self):
        """Which one it is decides whether you raise the budget or fix the prompt."""
        import inspect

        from app.services.clinical_case_generation_service import (
            ClinicalCaseGenerationService,
        )

        src = inspect.getsource(ClinicalCaseGenerationService.generate_diagnostic_puzzles)
        assert "truncated_reply" in src
        assert 'startswith("{")' in src and 'endswith("}")' in src


class TestThePromptActuallyDemandsTheExamFields:
    """Style rules lose to an explicit schema, and mine did.

    The exam standard was injected as PROSE before each prompt's OUTPUT FORMAT
    block, but the JSON schema in that block still specified the old shape —
    four options, clinical_context, no rationales. The model followed the
    schema, correctly, because it is the more specific instruction.

    Production proved it: the generated cardiology item had five options (the
    prose won there) but NO option_rationales, NO lead_in and NO
    evidence_source (the schema won there).

    So the schema must demand them too, not just the prose.
    """

    def _puzzle_prompt(self):
        from app.services.clinical_case_generation_service import (
            SYSTEM_PROMPT_DIAGNOSTIC_PUZZLE,
        )

        return SYSTEM_PROMPT_DIAGNOSTIC_PUZZLE

    def test_the_schema_asks_for_option_rationales_in_three_languages(self):
        p = self._puzzle_prompt()
        for key in ("option_rationales", "option_rationales_ru", "option_rationales_uz"):
            assert f'"{key}"' in p, key

    def test_the_schema_asks_for_a_lead_in(self):
        p = self._puzzle_prompt()
        for key in ("lead_in", "lead_in_ru", "lead_in_uz"):
            assert f'"{key}"' in p, key

    def test_the_schema_asks_for_named_evidence(self):
        assert '"evidence_source"' in self._puzzle_prompt()

    def test_the_schema_asks_for_five_options_not_four(self):
        p = self._puzzle_prompt()
        assert '"E": "..."' in p, "the schema still stops at D"
        assert '"A|B|C|D|E"' in p, "correct_answer still excludes E"

    def test_the_schema_asks_for_a_vignette(self):
        p = self._puzzle_prompt()
        for key in ("vignette", "vignette_ru", "vignette_uz"):
            assert f'"{key}"' in p, key

    def test_legacy_keys_are_kept_so_older_clients_do_not_break(self):
        """clinical_context/question are what the shipped renderer reads."""
        p = self._puzzle_prompt()
        assert '"clinical_context"' in p and '"question"' in p
