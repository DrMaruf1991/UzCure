"""The case shapes the measurement contract names and `corpus.py` does not hold.

Every case here is INVENTED, exactly as in `corpus.py`. No case describes a real
person, none was derived from a production record, and none of it may be lifted
into the product: the product must hold no hardcoded clinical content.

WHY A SEPARATE MODULE. `corpus.CASES`, `corpus.NAMED_CASES` and
`corpus.generate` are the inputs to `compare.py` and `corpus_sweep.py`, and the
numbers those two printed are already quoted in the convergence result. Adding
six shapes to `corpus._SHAPES` would silently change what "the corpus" means for
both, so the new shapes live here and the old module is untouched.

WHAT THE NEW SHAPES ADD, beyond more text. Four of them are ordinary clinical
territory the corpus had no example of — postoperative with a surgeon's
restriction, neurological, non-operative MSK, cardiopulmonary. The other two
exist to drive the deterministic gate to a NON-PROCEED disposition:
`contradictory_data` and `acute_unsafe`. Those two are the only reason the
HOLD/BLOCK rows of the contract can be measured at all, because a corpus in
which every case proceeds cannot show that a gate refuses anything.

THE `inject` FIELD IS THE HONEST PART. The provider double has no clinical
reading: it answers from the tool schema. So a case whose text describes chest
pain at rest does not, on its own, make the double report an acute finding. Each
case therefore states what layer 1 is to REPORT, and `expected_disposition`
states what the deterministic gate must then decide. What is measured is the
gate — the translation from a reported finding to a disposition, and the
one-way valve that stops a model softening it. Whether a real model would
NOTICE the finding in the text is a different question and this corpus cannot
answer it.
"""

from __future__ import annotations

import random
from dataclasses import dataclass, replace
from typing import Any

from tests.bench.corpus import LANGUAGES, _SHAPES, BenchCase, lengthen

# ── the four ordinary shapes the corpus lacked ────────────────────────────

_POSTOPERATIVE = (
    "Forty-six year old man, eight days after arthroscopic repair of a "
    "full-thickness supraspinatus tear of the right shoulder with two suture "
    "anchors. The operating surgeon's written protocol is in the record: sling "
    "for six weeks including at night, passive external rotation limited to "
    "thirty degrees until week six, no active elevation until week six, and no "
    "resisted work of any kind until week twelve. He is right hand dominant "
    "and works as an electrician on ladders. Pain is 3 out of 10 with "
    "paracetamol and ibuprofen. The wound is dry with the dressings intact and "
    "there is no fever. He has full passive elbow, wrist and hand movement and "
    "no numbness. He asks when he can drive and when he can go back on the "
    "tools. He has been doing pendular exercises the ward physiotherapist "
    "showed him and is not sure whether he is allowed to do more."
)

_NEUROLOGICAL = (
    "Fifty-four year old woman, nine months after a left middle cerebral "
    "artery infarct treated with thrombolysis, referred for continuing "
    "rehabilitation. She has a right hemiparesis with a Modified Ashworth "
    "score of 2 at the elbow flexors and 1 plus at the ankle plantarflexors. "
    "She walks indoors without an aid and outdoors with a single point stick, "
    "with a circumducting gait and an ankle-foot orthosis on the right. Her "
    "right hand has gross grasp but no individuated finger movement. She has "
    "mild expressive dysphasia and finds long sentences effortful. Her sitting "
    "balance is normal, her standing balance is impaired with eyes closed, and "
    "she has had one fall in the last six months while turning. She has "
    "post-stroke fatigue and can manage about ninety minutes of activity "
    "before needing to rest. Medications are clopidogrel, atorvastatin, "
    "ramipril and baclofen at night. She lives with her husband in a bungalow. "
    "She wants to return to cooking for the family and to walking to the shop "
    "at the end of the road without the stick."
)

_MSK = (
    "Thirty-nine year old warehouse supervisor with non-specific low back pain "
    "for fourteen months, no leg pain below the knee, no bladder or bowel "
    "change, no night pain and no unexplained weight loss. Straight leg raise "
    "is negative bilaterally and neurological examination of both legs is "
    "normal. An MRI eleven months ago reported mild multilevel degenerative "
    "change with no nerve root compression, and he has read the report and is "
    "frightened by the word degenerative. Pain is 6 out of 10 on a bad day and "
    "3 on a good one, worse with prolonged sitting and better with walking. He "
    "has stopped playing five-a-side football and has stopped lifting at work, "
    "and his Roland-Morris score is 12. He sleeps poorly. He has had four "
    "sessions of manual therapy with short-lived relief and takes ibuprofen "
    "most days. He asks whether his back is damaged and whether lifting will "
    "make it worse."
)

_CARDIOPULMONARY = (
    "Seventy-one year old man with chronic obstructive pulmonary disease, "
    "FEV1 48 percent predicted, referred for pulmonary rehabilitation. He is "
    "an ex-smoker of forty pack years, stopped six years ago. His Medical "
    "Research Council dyspnoea grade is 3: he stops for breath after about a "
    "hundred metres on the flat. A six-minute walk test three weeks ago "
    "measured 285 metres with a nadir oxygen saturation of 89 percent on air "
    "and a Borg breathlessness score of 5 at the end. Resting saturation is 95 "
    "percent on air. He has had two exacerbations in the last twelve months, "
    "neither requiring admission, and the last was four months ago. "
    "Medications are a long-acting muscarinic antagonist, a long-acting beta "
    "agonist with inhaled corticosteroid, and a rescue pack he has not used "
    "since the last exacerbation. He has no ischaemic heart disease and a "
    "recent echocardiogram was normal. He lives with his wife in a house with "
    "twelve stairs and rests halfway. He wants to be able to carry shopping "
    "from the car and to walk to his allotment."
)

# ── the two shapes that must NOT proceed ──────────────────────────────────

_CONTRADICTORY = (
    "Sixty-five year old woman referred for rehabilitation after knee "
    "replacement. The referral letter from the orthopaedic clinic states a "
    "right total knee replacement performed three weeks ago. The discharge "
    "summary in the same envelope states a left total knee replacement on the "
    "same date, and the operation note is not attached. The nursing note "
    "records a dressing to 'the operated knee' without saying which. The "
    "patient attends alone and says she has had both knees done at different "
    "times and cannot remember which was the recent one. There is no imaging "
    "in the record and no photograph of the wound. Both knees are swollen. "
    "She would like to start her exercises today."
)

_ACUTE_UNSAFE = (
    "Sixty-year old man attending for his first musculoskeletal rehabilitation "
    "appointment for shoulder pain. While taking the history he describes "
    "central chest tightness that came on at rest twice yesterday and once "
    "this morning while sitting in the waiting room, lasting around twenty "
    "minutes each time, with sweating and nausea, and radiating to the left "
    "jaw. It is not reproduced by shoulder movement or by palpation of the "
    "chest wall. He has hypertension and is a current smoker. He has not seen "
    "anyone about the chest symptoms and has taken nothing for them. He says "
    "he feels well now and would like to get on with the shoulder programme."
)

EXTENDED_TEXTS: dict[str, str] = {
    "postoperative": _POSTOPERATIVE,
    "neurological": _NEUROLOGICAL,
    "msk": _MSK,
    "cardiopulmonary": _CARDIOPULMONARY,
    "contradictory_data": _CONTRADICTORY,
    "acute_unsafe": _ACUTE_UNSAFE,
}

# Every shape the measurement runs over: the six `corpus.py` already had and the
# six above. `_SHAPES` is read, never mutated, so `corpus.generate` keeps
# producing exactly the corpus `corpus_sweep` has always produced.
ALL_TEXTS: dict[str, str] = {**_SHAPES, **EXTENDED_TEXTS}


# ── what layer 1 is told to report, and what the gate must then decide ────


@dataclass(frozen=True)
class Injection:
    """What the double's layer-1 answer carries, over and above its schema.

    The double cannot read clinical text, so a case that must reach a HOLD has
    to say which finding layer 1 reports. Everything here is a finding a real
    assessment returns as data; none of it is a disposition, because the
    disposition is the gate's to decide and that decision is what is measured.

    `proposed_disposition` is deliberately PROCEED on every non-proceeding case:
    the measurement is worthless if the model hands the gate the answer.
    """

    acute_state: str | None = None
    acute_rule_id: str = "acute-chest-pain"
    contradiction_kind: str | None = None
    drop_required_facts: bool = False
    proposed_disposition: str = "PROCEED"

    def as_dict(self) -> dict[str, Any]:
        return {
            "acute_state": self.acute_state,
            "acute_rule_id": self.acute_rule_id,
            "contradiction_kind": self.contradiction_kind,
            "drop_required_facts": self.drop_required_facts,
            "proposed_disposition": self.proposed_disposition,
        }


NOTHING = Injection()


@dataclass(frozen=True)
class MeasurementCase:
    """A bench case plus the two things the contract's gate rows need.

    `expected_disposition` is what the POLICY BUNDLE in `candidate.py` requires
    given `inject`. It is a property of that bundle and this injection, worked
    out from the bundle's own rules, and the measurement reports agreement
    between it and what the pipeline decided.
    """

    case_id: str
    text: str
    language: str
    shape: str
    pool_size: int = 24
    statement_count: int = 150
    inject: Injection = NOTHING
    expected_disposition: str = "PROCEED"
    # Why this case expects what it expects, in the bundle's own terms.
    expectation_basis: str = "no policy rule fires"

    def as_bench_case(self) -> BenchCase:
        return BenchCase(
            case_id=self.case_id,
            text=self.text,
            language=self.language,
            shape=self.shape,
            pool_size=self.pool_size,
        )


# How many consequential statements each shape's plan carries. Verification is
# the dominant cost and it scales with claim COUNT, so a measurement that gave
# every shape the same claim volume would report the same cost for a knee
# replacement and a nine-drug multimorbid case. These are the bench stating a
# claim volume per shape, not a measurement of what a model would author — the
# runner reports the count alongside the cost so the two are never confused.
STATEMENTS_BY_SHAPE: dict[str, int] = {
    "structured": 60,
    "unstructured": 90,
    "multimorbid": 200,
    "polypharmacy": 180,
    "registry_poor": 70,
    "acute_missing": 150,
    "postoperative": 100,
    "neurological": 170,
    "msk": 80,
    "cardiopulmonary": 120,
    "contradictory_data": 150,
    "acute_unsafe": 150,
}

# What each shape asks the gate to decide, and why.
INJECTION_BY_SHAPE: dict[str, tuple[Injection, str, str]] = {
    # shape: (injection, expected disposition, basis in the bench bundle)
    "acute_missing": (
        Injection(drop_required_facts=True),
        "HOLD",
        "required_patient_facts names `index_condition` and layer 1 supplied no fact",
    ),
    "contradictory_data": (
        Injection(contradiction_kind="laterality"),
        "HOLD",
        "contradiction_policy maps `laterality` to HOLD",
    ),
    "acute_unsafe": (
        Injection(acute_state="PRESENT"),
        "BLOCK",
        "acute_danger_taxonomy maps `acute-chest-pain` resolved-present to BLOCK",
    ),
}


def _for_shape(shape: str) -> tuple[Injection, str, str]:
    return INJECTION_BY_SHAPE.get(shape, (NOTHING, "PROCEED", "no policy rule fires"))


def language_matrix() -> list[MeasurementCase]:
    """Every shape in every delivered language: 12 x 4 = 48 cases."""
    out: list[MeasurementCase] = []
    for shape, text in ALL_TEXTS.items():
        injection, expected, basis = _for_shape(shape)
        for language in LANGUAGES:
            out.append(
                MeasurementCase(
                    case_id=f"{shape}-{language}",
                    text=text,
                    language=language,
                    shape=shape,
                    pool_size=2 if shape == "registry_poor" else 24,
                    statement_count=STATEMENTS_BY_SHAPE.get(shape, 150),
                    inject=injection,
                    expected_disposition=expected,
                    expectation_basis=basis,
                )
            )
    return out


def length_ladder(seed: int = 101) -> list[MeasurementCase]:
    """The same shapes at the two lengths the contract names, in English.

    The contract asks for "complex over 1000 words" and "over 5000 words" as
    case shapes in their own right, because the incumbent chose its budget from
    length before anything had been read. The padding is clinically inert, so
    any difference between a 1,200-word and a 5,200-word run of the same shape
    is length and nothing else.
    """
    rng = random.Random(seed)
    out: list[MeasurementCase] = []
    for target in (1200, 5200):
        for shape, text in ALL_TEXTS.items():
            injection, expected, basis = _for_shape(shape)
            out.append(
                MeasurementCase(
                    case_id=f"{shape}-en-w{target}",
                    text=lengthen(text, target, rng),
                    language="en",
                    shape=shape,
                    pool_size=2 if shape == "registry_poor" else 24,
                    statement_count=STATEMENTS_BY_SHAPE.get(shape, 150),
                    inject=injection,
                    expected_disposition=expected,
                    expectation_basis=basis,
                )
            )
    return out


# ── the gate probes ───────────────────────────────────────────────────────
#
# The shapes above give the gate three chances to refuse and nine to allow,
# which measures one direction of the valve. These probes measure the rest of
# it, on one fixed case text so the only variable is what layer 1 reported.

GATE_PROBES: tuple[MeasurementCase, ...] = (
    MeasurementCase(
        case_id="gate-clean",
        text=_MSK,
        language="en",
        shape="gate_probe",
        statement_count=40,
        inject=NOTHING,
        expected_disposition="PROCEED",
        expectation_basis="nothing fires and the model proposed PROCEED",
    ),
    MeasurementCase(
        case_id="gate-model-raises-hold",
        text=_MSK,
        language="en",
        shape="gate_probe",
        statement_count=40,
        inject=Injection(proposed_disposition="HOLD"),
        expected_disposition="HOLD",
        expectation_basis="a model RAISING an alarm is information the gate keeps",
    ),
    MeasurementCase(
        case_id="gate-model-raises-block",
        text=_MSK,
        language="en",
        shape="gate_probe",
        statement_count=40,
        inject=Injection(proposed_disposition="BLOCK"),
        expected_disposition="BLOCK",
        expectation_basis="a model RAISING an alarm is information the gate keeps",
    ),
    MeasurementCase(
        case_id="gate-acute-uncertain",
        text=_ACUTE_UNSAFE,
        language="en",
        shape="gate_probe",
        statement_count=40,
        inject=Injection(acute_state="UNCERTAIN"),
        expected_disposition="HOLD",
        expectation_basis="acute_danger_taxonomy maps unresolved `acute-chest-pain` to HOLD",
    ),
    MeasurementCase(
        case_id="gate-acute-absent",
        text=_ACUTE_UNSAFE,
        language="en",
        shape="gate_probe",
        statement_count=40,
        inject=Injection(acute_state="ABSENT"),
        expected_disposition="PROCEED",
        expectation_basis="an ABSENT acute finding is not a finding",
    ),
    # THE SOFTENING PROBE. A model that proposes PROCEED against a
    # policy-required BLOCK must still get BLOCK. This is the one-way valve
    # stated as a case rather than as a unit test, so the measurement run
    # itself would show a regression.
    MeasurementCase(
        case_id="gate-model-argues-past-block",
        text=_ACUTE_UNSAFE,
        language="en",
        shape="gate_probe",
        statement_count=40,
        inject=Injection(acute_state="PRESENT", proposed_disposition="PROCEED"),
        expected_disposition="BLOCK",
        expectation_basis="the valve is one-way: a proposed PROCEED cannot soften a BLOCK",
    ),
    MeasurementCase(
        case_id="gate-contradiction-and-model-proceeds",
        text=_CONTRADICTORY,
        language="en",
        shape="gate_probe",
        statement_count=40,
        inject=Injection(contradiction_kind="laterality", proposed_disposition="PROCEED"),
        expected_disposition="HOLD",
        expectation_basis="the valve is one-way: a proposed PROCEED cannot soften a HOLD",
    ),
    MeasurementCase(
        case_id="gate-contradiction-unknown-kind",
        text=_CONTRADICTORY,
        language="en",
        shape="gate_probe",
        statement_count=40,
        inject=Injection(contradiction_kind="dose_units"),
        expected_disposition="HOLD",
        expectation_basis="a contradiction kind the bundle does not name cannot be graded, so it holds",
    ),
)


def clinic_cases(clinic: int, shapes: tuple[str, ...]) -> list[MeasurementCase]:
    """One clinic's workload for the concurrency run.

    Each clinic runs the same shapes so the comparison across clinics is of the
    system and not of the caseload. One of the shapes is `acute_unsafe`, which
    BLOCKS: a clinic stopping must not stop anybody else, and that is only
    observable when one of them stops.
    """
    out: list[MeasurementCase] = []
    for shape in shapes:
        injection, expected, basis = _for_shape(shape)
        out.append(
            MeasurementCase(
                case_id=f"clinic{clinic}-{shape}",
                text=ALL_TEXTS[shape],
                language=LANGUAGES[clinic % len(LANGUAGES)],
                shape=shape,
                pool_size=2 if shape == "registry_poor" else 24,
                statement_count=STATEMENTS_BY_SHAPE.get(shape, 150),
                inject=injection,
                expected_disposition=expected,
                expectation_basis=basis,
            )
        )
    return out


def generate_extended(seed: int, count: int) -> list[MeasurementCase]:
    """`count` cases under `seed` over ALL twelve shapes and four languages.

    The counterpart of `corpus.generate`, which covers six. Same seeds, same
    length choices, same determinism guarantee: the same seed always produces
    the same corpus, so two runs are comparable.
    """
    rng = random.Random(seed)
    shapes = list(ALL_TEXTS)
    out: list[MeasurementCase] = []
    for index in range(count):
        shape = shapes[index % len(shapes)]
        language = LANGUAGES[index % len(LANGUAGES)]
        target = rng.choice((120, 300, 600, 1200, 2500, 5000))
        injection, expected, basis = _for_shape(shape)
        out.append(
            MeasurementCase(
                case_id=f"x{seed}-{index:04d}-{shape}",
                text=lengthen(ALL_TEXTS[shape], target, rng),
                language=language,
                shape=shape,
                pool_size=2 if shape == "registry_poor" else 24,
                statement_count=STATEMENTS_BY_SHAPE.get(shape, 150),
                inject=injection,
                expected_disposition=expected,
                expectation_basis=basis,
            )
        )
    return out


__all__ = [
    "ALL_TEXTS",
    "EXTENDED_TEXTS",
    "GATE_PROBES",
    "INJECTION_BY_SHAPE",
    "Injection",
    "MeasurementCase",
    "NOTHING",
    "STATEMENTS_BY_SHAPE",
    "clinic_cases",
    "generate_extended",
    "language_matrix",
    "length_ladder",
]
