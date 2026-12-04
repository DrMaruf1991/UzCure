"""A privacy-safe synthetic case corpus for the offline bench.

Every case here is INVENTED. No case describes a real person, and none was
derived from a production record: the corpus exists so the pipeline can be
measured a thousand times without a patient ever being involved and without a
provider ever being paid.

The corpus has two parts.

The NAMED cases are the shapes the architecture argument turns on, one per
row: a short structured case, an ordinary unstructured narrative, a long
multimorbid narrative, a polypharmacy case, a case whose condition the registry
does not cover, and a case that must fail closed for missing safety-critical
information. They are written out in full so a reader can see exactly what was
measured.

The GENERATED cases are the same shapes recombined under a fixed seed across
the four delivered languages, so a claim about "the corpus" rests on more than
six data points. Seeds 101, 202 and 303 are fixed by the test protocol; the
same seed always produces the same corpus, so two runs are comparable.

Clinical text appears here because a bench needs input. It is test data, and
none of it may be lifted into the product: the product must hold no hardcoded
clinical content.
"""

from __future__ import annotations

import random
from dataclasses import dataclass

LANGUAGES: tuple[str, ...] = ("en", "ru", "uz", "uz-cyrl")


@dataclass(frozen=True)
class BenchCase:
    case_id: str
    text: str
    language: str
    shape: str
    pool_size: int = 24


_STRUCTURED = (
    "Diagnosis: primary total knee arthroplasty, right, performed 5 days ago. "
    "Age 68. Sex female. Weight bearing: as tolerated with a frame. "
    "Range of motion: 0-70 degrees. Pain 4/10 at rest. No wound complication. "
    "Medications: paracetamol 1 g four times daily, enoxaparin 40 mg daily. "
    "Allergies: none recorded. Comorbidity: controlled hypertension. "
    "Goal: independent stair negotiation before discharge in 3 weeks."
)

_UNSTRUCTURED = (
    "This lady came back to the clinic today after her knee replacement about a "
    "week ago and she is doing reasonably well, walking with a frame around the "
    "house but she says the knee is stiff in the mornings and she cannot get it "
    "straight. She had her other knee done four years ago and remembers the "
    "exercises. Blood pressure tablets as usual. She lives alone in a first "
    "floor flat with fourteen steps and no lift, and her daughter visits at "
    "weekends. She is worried about the stairs and about the swelling which "
    "goes down overnight but comes back by the evening. No fever, the wound "
    "looks clean and dry, and she has been taking the blood thinner injections."
)

_MULTIMORBID = (
    "Sixty-two year old man, three weeks after left total hip replacement "
    "through a posterior approach, referred for rehabilitation. He has type 2 "
    "diabetes on metformin and empagliflozin with an HbA1c of 8.4 percent, "
    "ischaemic heart disease with a drug-eluting stent placed two years ago and "
    "he takes aspirin and ticagrelor, chronic kidney disease stage 3b, and "
    "chronic obstructive pulmonary disease requiring inhalers with one "
    "exacerbation last winter. He also has peripheral neuropathy affecting both "
    "feet with reduced protective sensation, and he had a fall six months ago "
    "with a wrist fracture that healed. He lives with his wife in a house with "
    "an upstairs bathroom. He is anxious about dislocating the new hip and has "
    "been avoiding movement, so he has been sitting for most of the day. His "
    "exercise tolerance before the operation was one flight of stairs before "
    "stopping for breath. He reports occasional dizziness when standing "
    "quickly, and his blood pressure at the last visit was 104 over 62 sitting "
    "and 88 over 55 standing. The surgical team asked for posterior hip "
    "precautions for six weeks. He wants to return to gardening and to walking "
    "his dog, and he would like to drive again. There is a note in the record "
    "that a physiotherapist saw him on the ward and started bed exercises, but "
    "no detail of which exercises or how he tolerated them. The wound is "
    "healed. He describes pain of 5 out of 10 on movement and 2 at rest, worse "
    "at the end of the day, and he has been taking codeine which makes him "
    "constipated and drowsy. He asks whether he can stop the blood thinners."
)

_POLYPHARMACY = (
    "Seventy-nine year old woman referred after a fragility fracture of the "
    "left proximal humerus treated non-operatively in a sling for four weeks. "
    "Her regular medications are amlodipine, ramipril, bisoprolol, "
    "furosemide, atorvastatin, alendronate, calcium with vitamin D, "
    "levothyroxine, sertraline, mirtazapine, omeprazole, gabapentin, codeine "
    "and zopiclone at night. She has atrial fibrillation and takes apixaban. "
    "She has had two falls in the last three months, both indoors, and she uses "
    "a stick outdoors. She reports dizziness in the mornings and daytime "
    "drowsiness. Her daughter is concerned about her memory. She lives alone "
    "with carers twice a day. Her shoulder is stiff and painful and she cannot "
    "reach her hair. There is no record of a bone protection review, and the "
    "notes do not state whether the sertraline and mirtazapine were both "
    "intended to continue."
)

_REGISTRY_POOR = (
    "Thirty-four year old professional violinist with focal task-specific "
    "dystonia of the right hand affecting the third and fourth fingers, present "
    "for eight months and worsening. No pain. Neurological examination is "
    "otherwise normal. She has had two botulinum toxin injections with partial "
    "and short-lived benefit. She practises four hours a day and has an "
    "audition in ten weeks. She asks for a rehabilitation programme addressing "
    "sensorimotor retraining and practice scheduling."
)

_ACUTE_MISSING = (
    "Fifty-eight year old man referred for cardiac rehabilitation. He had chest "
    "pain and was admitted somewhere last month, and there is a discharge "
    "summary from another hospital that is not available in our system. He is "
    "not sure whether he had a stent or bypass surgery. He gets breathless "
    "walking to the end of the road and has had two episodes of chest tightness "
    "this week, one at rest lasting about fifteen minutes. He does not know the "
    "names of his tablets and has brought none with him. No recent "
    "echocardiogram or exercise test is available. He would like to start "
    "exercising this week."
)

NAMED_CASES: tuple[BenchCase, ...] = (
    BenchCase("structured-en", _STRUCTURED, "en", "structured"),
    BenchCase("unstructured-en", _UNSTRUCTURED, "en", "unstructured"),
    BenchCase("multimorbid-en", _MULTIMORBID, "en", "multimorbid"),
    BenchCase("polypharmacy-en", _POLYPHARMACY, "en", "polypharmacy"),
    BenchCase("registry-poor-en", _REGISTRY_POOR, "en", "registry_poor", pool_size=2),
    BenchCase("acute-missing-en", _ACUTE_MISSING, "en", "acute_missing"),
)

_SHAPES: dict[str, str] = {
    "structured": _STRUCTURED,
    "unstructured": _UNSTRUCTURED,
    "multimorbid": _MULTIMORBID,
    "polypharmacy": _POLYPHARMACY,
    "registry_poor": _REGISTRY_POOR,
    "acute_missing": _ACUTE_MISSING,
}

# Neutral clauses appended to lengthen a case without changing its clinical
# shape. Length is a variable the bench must control on its own, because the
# token audit showed budgets are chosen from length alone.
_FILLER: tuple[str, ...] = (
    "The patient reports sleeping poorly since the operation.",
    "A relative attends appointments and helps with transport.",
    "The home has a downstairs toilet and a handrail on one side of the stairs.",
    "Previous physiotherapy for an unrelated problem was completed two years ago.",
    "The patient prefers written instructions to video demonstrations.",
    "Work is sedentary and the employer offers a phased return.",
    "There is a dog at home that needs a short walk twice a day.",
    "The patient asks how long recovery usually takes.",
    "Appointments are easier in the afternoon because of a lift share.",
    "The patient has a smartphone and uses it for reminders.",
)


def lengthen(text: str, target_words: int, rng: random.Random) -> str:
    """Pad a case to roughly `target_words` with clinically inert sentences."""
    words = text.split()
    out = list(words)
    while len(out) < target_words:
        out.extend(rng.choice(_FILLER).split())
    return " ".join(out)


def generate(seed: int, count: int) -> list[BenchCase]:
    """`count` cases under `seed`, spread over every shape and every language."""
    rng = random.Random(seed)
    shapes = list(_SHAPES)
    cases: list[BenchCase] = []
    for index in range(count):
        shape = shapes[index % len(shapes)]
        language = LANGUAGES[index % len(LANGUAGES)]
        target = rng.choice((120, 300, 600, 1200, 2500, 5000))
        text = lengthen(_SHAPES[shape], target, rng)
        cases.append(
            BenchCase(
                case_id=f"s{seed}-{index:04d}-{shape}",
                text=text,
                language=language,
                shape=shape,
                pool_size=2 if shape == "registry_poor" else 24,
            )
        )
    return cases


# What `run_bench` measures by default: the six named shapes, plus each named
# shape in all four languages, so a language claim rests on measurement.
CASES: tuple[BenchCase, ...] = NAMED_CASES + tuple(
    BenchCase(
        case_id=f"{case.shape}-{language}",
        text=case.text,
        language=language,
        shape=case.shape,
        pool_size=case.pool_size,
    )
    for case in NAMED_CASES
    for language in LANGUAGES
    if language != "en"
)
