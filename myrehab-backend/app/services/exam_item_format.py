"""USMLE / MRCP single-best-answer item format.

WHY THIS EXISTS
---------------
The clinical cases read like teaching notes: a paragraph, a question, four
options, one explanation. Physicians sitting USMLE Step 2/3 or MRCP Part 1/2
expect a specific, recognisable item structure, and the difference is not
cosmetic — a well-formed item is what makes the distractors diagnostic and the
explanation useful.

WHAT A REAL EXAM ITEM HAS THAT THE OLD ONES DID NOT
---------------------------------------------------
  * a VIGNETTE in canonical order: age/sex → presentation + duration → PMH and
    drugs → examination WITH VITALS → investigations WITH UNITS and reference
    ranges. Numbers without units are the single most common tell of a
    generated item.
  * a LEAD-IN using the standard single-best-answer phrasing, so the task is
    unambiguous ("Which of the following is the MOST likely diagnosis?").
  * FIVE options A–E. Four is a teaching quiz; five is the exam standard and
    materially changes guess rate.
  * a rationale for EVERY option, not just the key. Knowing why B is wrong is
    the entire point of an MRCP-style item — a distractor with no rationale
    teaches nothing.
  * a named EVIDENCE SOURCE: a society guideline or landmark trial, with year.
  * a one-line HIGH-YIELD PEARL, which is what the doctor actually remembers.

Kept as a shared constant rather than inlined into each prompt so all three
case types emit the SAME structure — the renderer and the answer-checker both
depend on that, and three prompts drifting apart is how the shapes diverge.
"""

from __future__ import annotations

OPTION_KEYS: tuple[str, ...] = ("A", "B", "C", "D", "E")

# Canonical single-best-answer lead-ins. The model is told to choose one rather
# than invent phrasing, because "What do you think about this patient?" is not
# an exam item and cannot be marked.
LEAD_IN_STEMS: tuple[str, ...] = (
    "Which of the following is the MOST likely diagnosis?",
    "Which of the following is the MOST appropriate next step in management?",
    "Which of the following is the MOST appropriate initial investigation?",
    "Which of the following is the MOST likely underlying mechanism?",
    "Which of the following is the MOST appropriate definitive treatment?",
    "Which of the following is the SINGLE most likely causative organism?",
)

EXAM_STYLE_RULES = """
═══════════════════════════════════════════════════════════════════
EXAM ITEM STANDARD — USMLE Step 2/3 and MRCP Part 1/2
═══════════════════════════════════════════════════════════════════

Write a SINGLE BEST ANSWER item of the quality a candidate would meet in the
real examination. Not a teaching summary, not a quiz.

1. VIGNETTE, in this order and nothing else:
     age and sex → presenting complaint WITH DURATION → relevant PMH and
     current drugs → examination findings INCLUDING VITAL SIGNS →
     investigations WITH UNITS AND REFERENCE RANGES.
   Every laboratory value carries its unit and normal range, e.g.
   "creatinine 184 micromol/L (60-110)". A number with no unit is a defect.
   No diagnosis, no eponym and no interpretation appears in the vignette —
   the candidate must derive it.

2. LEAD-IN: use one of these EXACTLY, unchanged:
{lead_ins}

3. OPTIONS: EXACTLY five, keys "A".."E".
     - all plausible to a candidate who has not reasoned it through
     - homogeneous: five diagnoses, or five drugs, or five next steps —
       never a mixture
     - similar length and grammatical form, so length does not cue the key
     - no "all of the above", no "none of the above", no negatives
     - exactly ONE is defensibly correct on current evidence

4. OPTION RATIONALES: one line for EVERY option, including the key. For a
   distractor, say what it WOULD require and why this patient does not fit.
   This is the part that teaches.

5. EVIDENCE: name a real society guideline or landmark trial WITH YEAR, from
   the subspecialty's own acknowledged bodies where one applies. Never invent
   a citation. If none is certain, say which body publishes on the topic.

6. HIGH-YIELD PEARL: one sentence the doctor will remember at the bedside.

7. Difficulty is honest: "beginner" is recognised on sight, "intermediate"
   needs one inference, "advanced" needs two or discriminates guideline nuance.
"""

# The structural contract every case type emits. Consumers (renderer, answer
# checker, translator) depend on these exact keys.
EXAM_ITEM_JSON_SHAPE = """
    "vignette": "Full clinical vignette per the rules above.",
    "vignette_ru": "Russian vignette",
    "vignette_uz": "Uzbek vignette",
    "lead_in": "One of the permitted lead-in stems, verbatim.",
    "lead_in_ru": "Russian lead-in",
    "lead_in_uz": "Uzbek lead-in",
    "options": {"A": "...", "B": "...", "C": "...", "D": "...", "E": "..."},
    "options_ru": {"A": "...", "B": "...", "C": "...", "D": "...", "E": "..."},
    "options_uz": {"A": "...", "B": "...", "C": "...", "D": "...", "E": "..."},
    "correct_answer": "A|B|C|D|E",
    "option_rationales": {"A": "why right or wrong", "B": "...", "C": "...", "D": "...", "E": "..."},
    "option_rationales_ru": {"A": "...", "B": "...", "C": "...", "D": "...", "E": "..."},
    "option_rationales_uz": {"A": "...", "B": "...", "C": "...", "D": "...", "E": "..."},
    "explanation": "Why the key is correct, on current evidence.",
    "explanation_ru": "Russian explanation",
    "explanation_uz": "Uzbek explanation",
    "high_yield_pearl": "One memorable sentence.",
    "high_yield_pearl_ru": "Russian pearl",
    "high_yield_pearl_uz": "Uzbek pearl",
    "evidence_source": "Named guideline or trial WITH YEAR.",
    "subspecialty_topic": "The blueprint area this item tests.",
    "references": ["Real citation"]
"""


def exam_style_block() -> str:
    """The style rules with the permitted lead-ins interpolated."""
    lead_ins = "\n".join(f'     - "{s}"' for s in LEAD_IN_STEMS)
    return EXAM_STYLE_RULES.format(lead_ins=lead_ins)


# ── validation ───────────────────────────────────────────────────────────────
#
# The model is asked for this shape; it is not trusted to deliver it. A case
# that reaches a doctor with four options, a missing rationale or an answer key
# outside its own options is worse than no case — it is unmarkable.


def validate_exam_item(content: dict) -> tuple[bool, list[str]]:
    """Check a generated item against the format. Returns (ok, problems)."""
    problems: list[str] = []
    if not isinstance(content, dict):
        return False, ["content is not an object"]

    options = content.get("options")
    if not isinstance(options, dict):
        problems.append("options missing or not an object")
    else:
        keys = tuple(sorted(options))
        if keys != OPTION_KEYS:
            problems.append(f"options must be exactly A-E, got {list(keys)}")
        empty = [k for k, v in options.items() if not (isinstance(v, str) and v.strip())]
        if empty:
            problems.append(f"empty option text: {sorted(empty)}")

    key = content.get("correct_answer")
    if key not in OPTION_KEYS:
        problems.append(f"correct_answer must be one of A-E, got {key!r}")
    elif isinstance(options, dict) and key not in options:
        problems.append(f"correct_answer {key!r} is not among the options")

    rationales = content.get("option_rationales")
    if not isinstance(rationales, dict):
        problems.append("option_rationales missing — a distractor without one teaches nothing")
    else:
        missing = [k for k in OPTION_KEYS if not str(rationales.get(k, "")).strip()]
        if missing:
            problems.append(f"no rationale for option(s) {missing}")

    for field in ("vignette", "lead_in", "explanation"):
        if not str(content.get(field, "")).strip():
            problems.append(f"{field} is empty")

    lead_in = str(content.get("lead_in", "")).strip()
    if lead_in and lead_in not in LEAD_IN_STEMS:
        problems.append(f"lead_in is not a permitted single-best-answer stem: {lead_in!r}")

    if not str(content.get("evidence_source", "")).strip():
        problems.append("evidence_source is empty — an item must name its evidence")

    return (not problems), problems
