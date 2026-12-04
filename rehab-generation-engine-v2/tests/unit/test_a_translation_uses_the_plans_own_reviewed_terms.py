"""A presented text is written in its locale's script, and the plan's reviewed texts are used verbatim.

Preview 2026-10-07: translation calls that saw only English sentences rendered a
rehab term anew - "weight-bearing" as weight loss, "armrests" as crutches -
while the same screen showed the registry's reviewed text for the same exercise.
One uz-cyrl answer of 26 came back in Latin script.

Under the three-call contract (owner, 2026-10-09) no request translates a
reviewed registry text. At generation the registry's reviewed four-language
texts are merged over any author rendering of the same English before VERIFY
(candidate_pipeline, AUDITOR R7) and judged there; derive_presentations presents
a reviewed text only when the judged text IS the reviewed one, so an author's
own rendering can never replace it. In a doctor-edit refresh a reviewed text is
never in the translation request: it is presented from the registry, judged in
the check only when no earlier check proved that exact content. An answer in the
other script is refused before any judgement and its language stays closed - no
redo round exists.

LOST GUARANTEE (reported, not restated away): the retired translator received the
plan's reviewed four-language registry texts as a terminology reference (preview
A/B 2026-10-07: 23 flagged sentences without it, 7 with it). Neither request that
now writes a translation carries it - the four-language AUTHOR is sent each
registry instruction in English only (pipeline/sources.py `_candidate_row`, its
target language is the English master's) and the refresh translation request
carries only its source. The last two tests state that guarantee and fail.
"""
import json
from copy import deepcopy
from types import SimpleNamespace

from app.features.plan_generation.application import plan_presentations as p
from tests.unit.refresh_double import RefreshDouble, author_pairs, confirmed, refresh, translation_of

INSTRUCTION = "Stand up from a firm chair with armrests and sit down slowly."
PLAN = {"phases": [{"goal": "Walk 20 metres with the frame twice a day.", "exercises": [
    {"exercise_id": "EX-1", "name": "Sit to stand", "instructions": INSTRUCTION, "sets": 2, "reps": 8,
     "notes": "Use the armrests while the transfer is unsteady.",
     "precautions": "Stop if you become breathless, dizzy or unsteady."}]}]}
ROW = SimpleNamespace(exercise_id="EX-1", registry_content_sha256="a" * 64, canonical_name="Sit to stand",
                      display_name_en="Sit to stand", display_name_ru="Вставание со стула",
                      display_name_uz_latn="Stuldan turish", display_name_uz_cyrl="Стулдан туриш",
                      instructions={"en": INSTRUCTION, "ru": "Вставайте со стула с подлокотниками медленно.",
                                    "uz-Latn": "Tirsak tayanchli stuldan sekin turing.",
                                    "uz-Cyrl": "Тирсак таянчли стулдан секин туринг."})
STORED = {"ru": (ROW.display_name_ru, ROW.instructions["ru"]),
          "uz": (ROW.display_name_uz_latn, ROW.instructions["uz-Latn"]),
          "uz-cyrl": (ROW.display_name_uz_cyrl, ROW.instructions["uz-Cyrl"])}
INSTRUCTIONS = "phases.0.exercises.0.instructions"
NAME = "phases.0.exercises.0.name"


def _master():
    return p.make_master(deepcopy(PLAN), [ROW])


def _exercise(master, row, lang):
    return p.materialize_presentation(master, row, expected_language=lang)["phases"][0]["exercises"][0]


def test_generation_presents_the_reviewed_registry_texts_verbatim_in_every_language():
    master = _master()
    assert {NAME, INSTRUCTIONS} <= {path for path, b in master["registry_text_bindings"].items() if b["state"] == "BOUND"}
    pairs = author_pairs(master)
    views = p.derive_presentations(master=master, requested="uz-cyrl", pairs=pairs, fidelity=confirmed(pairs))
    for lang, (name, instruction) in STORED.items():
        row = views["presentations"][lang]
        assert row["state"] == "READY", row
        exercise = _exercise(master, row, lang)
        assert (exercise["name"], exercise["instructions"]) == (name, instruction)
        # The reviewed texts are never authored-translation paths.
        assert not {NAME, INSTRUCTIONS} & set(row["text_by_path"])
        assert row["registry_verified"] == {NAME: "a" * 64, INSTRUCTIONS: "a" * 64}


def test_an_author_rendering_of_a_reviewed_text_never_replaces_it():
    """Were the author's own rendering of the registry instruction to reach the
    verifier in place of the reviewed text, the reviewed text is still what every
    locale presents: a registry text is presented by its registry identity
    (candidate 44, Fable C41), never by what the author wrote for it."""
    master = _master()
    pairs = author_pairs(master)
    pairs[INSTRUCTION] = {lang: translation_of("Stand up with crutches.", lang) for lang in p.LANGUAGES[1:]}
    views = p.derive_presentations(master=master, requested="ru", pairs=pairs, fidelity=confirmed(pairs))
    reviewed = master["registry_text_bindings"]
    bound_path = next(path for path, b in reviewed.items() if b["text_by_language"]["en"] == INSTRUCTION)
    for lang in p.LANGUAGES[1:]:
        row = views["presentations"][lang]
        assert row["state"] == "READY", row
        # the stored text is presented from its registry binding (by identity), never from the pair
        assert row["registry_verified"][bound_path] == reviewed[bound_path]["registry_content_sha256"]
        assert bound_path not in row["text_by_path"]
        body = p.materialize_presentation(master, row, expected_language=lang)
        _, pi, _, ei, field = bound_path.split(".")
        presented = body["phases"][int(pi)]["exercises"][int(ei)][field]
        assert presented == reviewed[bound_path]["text_by_language"][lang]
        assert presented != pairs[INSTRUCTION][lang]


def test_a_doctor_edit_refresh_never_translates_a_reviewed_text_and_presents_it_verbatim():
    master = _master()
    pairs = author_pairs(master)
    generated = p.derive_presentations(master=master, requested="uz-cyrl", pairs=pairs, fidelity=confirmed(pairs))
    edited = deepcopy(PLAN)
    edited["phases"][0]["exercises"][0]["notes"] = "Use the armrests until the transfer is steady for 3 days."
    revised = p.revise_master(edited, master, [ROW])
    previous = p.invalidate_presentations(revised, generated, master)
    double = RefreshDouble()
    views, _, _, _ = refresh(revised, double, requested="uz-cyrl", previous=previous, previous_master=master)
    assert double.stages() == [p.TRANSLATE_STAGE, p.VERIFY_STAGE]
    # Only the doctor's changed sentence is translated; the reviewed texts were
    # proved for this exact content at generation, so they are not re-judged either.
    assert double.translated_paths() == ["phases.0.exercises.0.notes"]
    assert not {NAME, INSTRUCTIONS} & set(double.checked())
    for lang, (name, instruction) in STORED.items():
        row = views["presentations"][lang]
        assert row["state"] == "READY", row
        exercise = _exercise(revised, row, lang)
        assert (exercise["name"], exercise["instructions"]) == (name, instruction)


def test_a_reviewed_text_no_check_proved_is_judged_as_given_never_translated():
    master = _master()
    double = RefreshDouble()
    views, _, _, _ = refresh(master, double, requested="ru", registry_proofs={})
    assert not {NAME, INSTRUCTIONS} & set(double.translated_paths())
    judged = double.checked()
    for lang, (name, instruction) in STORED.items():
        assert judged[INSTRUCTIONS][lang] == instruction and judged[NAME][lang] == name
        row = views["presentations"][lang]
        assert row["state"] == "READY", row
        assert (_exercise(master, row, lang)["instructions"]) == instruction


def test_an_answer_in_the_other_script_is_never_judged_and_keeps_its_language_closed():
    def latin_uz_cyrl(answer, payload):
        for texts in answer.values():
            if "uz_cyrl" in texts:
                texts["uz_cyrl"] = translation_of("Translated plainly in Latin letters", "uz")
    double = RefreshDouble(alter=latin_uz_cyrl)
    views, _, _, _ = refresh(_master(), double, requested="uz-cyrl", registry_proofs={})
    # No redo round: the two requests are all there is, and the Latin answer is never sent to the checker.
    assert double.stages() == [p.TRANSLATE_STAGE, p.VERIFY_STAGE]
    check = json.loads(next(r for r in double.requests if r.tool_name == p.VERIFY_STAGE).user_message)
    translated = json.loads(next(r for r in double.requests if r.tool_name == p.TRANSLATE_STAGE).user_message)["source"]["entries"]
    assert all("uz_cyrl" not in check["translations"].get(key, {}) for key in translated)
    uz_cyrl = views["presentations"]["uz-cyrl"]
    assert (uz_cyrl["state"], uz_cyrl["text_by_path"]) == ("UNVERIFIED", {})
    assert views["displayed_language"] == "en"
    assert all(views["presentations"][lang]["state"] == "READY" for lang in ("ru", "uz"))


def test_generation_refuses_an_author_text_in_the_other_script_before_any_verdict_counts():
    master = _master()
    pairs = author_pairs(master)
    goal = PLAN["phases"][0]["goal"]
    pairs[goal]["uz-cyrl"] = translation_of(goal, "uz")  # Latin letters for Uzbek Cyrillic
    views = p.derive_presentations(master=master, requested="uz-cyrl", pairs=pairs, fidelity=confirmed(pairs))
    uz_cyrl = views["presentations"]["uz-cyrl"]
    assert (uz_cyrl["state"], uz_cyrl["reason"], uz_cyrl["text_by_path"]) == (
        "UNVERIFIED", "presentation_script_mismatch", {})
    assert all(views["presentations"][lang]["state"] == "READY" for lang in ("ru", "uz"))


def test_a_code_kept_in_its_english_form_is_not_a_wrong_script():
    assert not p.wrong_script("TUG", "TUG", "uz-cyrl")
    assert p.wrong_script("Walk 20 metres.", "Yuring 20 metr.", "uz-cyrl")
    assert not p.wrong_script("Walk 20 metres.", "Юринг 20 метр.", "uz-cyrl")


# ── the reviewed texts as terminology reference: LOST, these two fail ─────────


def test_the_four_language_author_reads_the_reviewed_texts_of_the_rows_it_is_offered():
    import asyncio

    from app.features.plan_generation.application.candidate_pipeline import CandidatePipeline
    from app.features.plan_generation.application.candidate_recovery import CandidateRecoveryProvider
    from app.features.plan_generation.policy.bundle import bundle_from_payload
    from tests.bench import candidate_hooks
    from tests.bench.candidate import BENCH_POLICY_PAYLOAD
    from tests.bench.fixtures import BenchEvidence, BenchExerciseRepo
    from tests.bench.schema_double import SchemaDrivenProvider

    sent = []

    class Provider(SchemaDrivenProvider):
        async def call_with_tool(self, req):
            sent.append(req)
            return await super().call_with_tool(req)

    async def no_sleep(_):
        pass

    repo = BenchExerciseRepo()
    pipe = CandidatePipeline(llm=CandidateRecoveryProvider(Provider(hooks=candidate_hooks.HOOKS), sleep=no_sleep),
                             evidence_retriever=BenchEvidence(), exercise_repo=repo,
                             policy=bundle_from_payload(BENCH_POLICY_PAYLOAD), provider_name="bench")
    asyncio.run(pipe.run(case_text="Adult after knee surgery. Walking with a frame and clinically stable.",
                         target_language="uz-cyrl", source_ids=["case_history"],
                         presentation_contract_version=p.MASTER_CONTRACT))
    author = next(r for r in sent if r.generation_stage == "author_grounded_rehabilitation_plan")
    offered = [row for row in repo.pool if row.instructions["en"] in author.user_message]
    assert offered, "the author is offered registry rows"
    missing = [(row.exercise_id, locale) for row in offered for locale in ("ru", "uz-Latn", "uz-Cyrl")
               if row.instructions[locale] not in author.user_message]
    assert not missing, f"reviewed texts the four-language author never sees: {missing[:6]}"


def test_a_refresh_translation_carries_the_plans_reviewed_texts():
    master = _master()
    pairs = author_pairs(master)
    generated = p.derive_presentations(master=master, requested="ru", pairs=pairs, fidelity=confirmed(pairs))
    edited = deepcopy(PLAN)
    edited["phases"][0]["exercises"][0]["notes"] = "Use the armrests until the transfer is steady for 3 days."
    revised = p.revise_master(edited, master, [ROW])
    double = RefreshDouble()
    refresh(revised, double, previous=p.invalidate_presentations(revised, generated, master), previous_master=master)
    translation = next(r for r in double.requests if r.tool_name == p.TRANSLATE_STAGE)
    request = translation.user_message + translation.system[0]["text"]
    missing = [lang for lang, (_, instruction) in STORED.items() if instruction not in request]
    assert not missing, f"the refresh translates without the plan's reviewed texts in {missing}"
