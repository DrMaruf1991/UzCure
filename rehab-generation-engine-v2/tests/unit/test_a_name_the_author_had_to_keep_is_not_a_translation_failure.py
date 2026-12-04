"""A name the author was required to keep is not a word it failed to translate.

REPRODUCED FIRST, with the exact sentence production job 05d87aca wrote (Uzbek
Cyrillic, build 46b2469, 2026-09-07):

    "3-ҳафта охирида Berg Balance Scale, Timed Up and Go ва 6-minute walk test
     натижаларини бошланғич кўрсаткичлар билан солиштиринг."

    foreign_prose_words(...) -> ['minute', 'walk', 'test']   ->  self_check.ok False

The plan is correct. The author prompt REQUIRES standardised instrument names to
keep their published form, and two of the three in that sentence are ignored
only because they are capitalised.

WHY NO CHECKER RULE CAN SEPARATE THEM. Measured on the three cases together:

    legitimate instrument name  "6-minute walk test"     3 tokens
    the defect it was built for "…затем reassessment."   1 token
    a genuinely leaked sentence                         10 tokens

Any threshold that passes the instrument name also passes the single leaked word
the check exists to catch. Capitalisation does not separate them; this
instrument is lowercase. The only rule that would work is a list of clinical
instrument names in application code, which the mandate forbids.

So the root is not the checker: the prompt created an obligation the checker had
no way to observe. The author declares what it kept, per plan, and the check
honours exactly that.
"""

from __future__ import annotations

from app.features.plan_generation.domain.entities import GeneratedPlan, PlanLanguage
from app.features.plan_generation.infrastructure.language_check import foreign_prose_words

LIVE = (
    "3-ҳафта охирида Berg Balance Scale, Timed Up and Go ва 6-minute walk test "
    "натижаларини бошланғич кўрсаткичлар билан солиштиринг."
)
LEAK = "Пациент walks fifty metres indoors with a single point stick and close supervision ежедневно."
ONE_WORD = "Фаза 1: 4 недели, затем reassessment."


def test_the_production_sentence_still_fails_when_nothing_is_declared():
    """The reproduction. Without a declaration the behaviour is unchanged."""
    assert foreign_prose_words(LIVE, PlanLanguage.UZ_CYRILLIC) == ["minute", "walk", "test"]


def test_it_passes_once_the_author_declares_the_instrument():
    assert foreign_prose_words(LIVE, PlanLanguage.UZ_CYRILLIC, ["6-minute walk test"]) == []


def test_the_capitalised_names_never_needed_declaring():
    """Berg Balance Scale and Timed Up and Go are in the same sentence and were
    already correct. The change must not depend on declaring them."""
    assert foreign_prose_words(LIVE, PlanLanguage.UZ_CYRILLIC, ["6-minute walk test"]) == []


def test_a_leaked_sentence_still_fails():
    assert len(foreign_prose_words(LEAK, PlanLanguage.RU)) >= 8


def test_the_single_leaked_word_it_was_written_for_still_fails():
    assert foreign_prose_words(ONE_WORD, PlanLanguage.RU) == ["reassessment"]


def test_a_declaration_cannot_silence_the_rest_of_a_leak():
    """An over-broad declaration exempts only the words it literally covers."""
    left = foreign_prose_words(
        LEAK, PlanLanguage.RU, ["walks fifty metres indoors with a single point stick"]
    )
    assert left, "declaring part of a leak must not clear the whole sentence"


def test_declaring_a_phrase_the_plan_does_not_contain_exempts_nothing():
    assert len(foreign_prose_words(LEAK, PlanLanguage.RU, ["some other phrase entirely"])) >= 8


def test_the_declaration_is_bounded_and_defaults_to_nothing():
    """The cap is part of the contract: a model cannot declare its way out with
    an unbounded list, and a plan written before the field existed still has
    none. Asserted on the field itself, so the test does not have to build a
    whole valid plan to check a default."""
    field = GeneratedPlan.model_fields["untranslated_terms"]
    assert field.default_factory() == []
    assert any(getattr(m, "max_length", None) == 24 for m in field.metadata), field.metadata


def test_the_declaration_field_is_not_scored_against_the_plans_script():
    """A defect introduced BY this change and caught by re-running the deployed
    system. Staging job 1139ecc2 (Russian, 2026-09-07) reported `wrong-script
    fields: untranslated_terms.7` about a correctly declared Latin drug name:
    the field that exists to hold names in another script was being flagged for
    holding them."""
    from app.features.plan_generation.infrastructure.language_check import (
        script_mismatch_paths,
    )

    plan = {
        "phases": [{"phase_name": "Фаза 1", "goal": "Ходьба по ровной поверхности"}],
        "untranslated_terms": ["Apixaban", "6-minute walk test", "Berg Balance Scale"],
    }
    assert script_mismatch_paths(plan, PlanLanguage.RU) == []


def test_a_genuinely_wrong_script_field_still_fails():
    from app.features.plan_generation.infrastructure.language_check import (
        script_mismatch_paths,
    )

    plan = {
        "phases": [{"phase_name": "Phase 1 walking", "goal": "Walk further each week"}],
        "untranslated_terms": ["Apixaban"],
    }
    assert script_mismatch_paths(plan, PlanLanguage.RU) == [
        "phases.0.phase_name",
        "phases.0.goal",
    ]
