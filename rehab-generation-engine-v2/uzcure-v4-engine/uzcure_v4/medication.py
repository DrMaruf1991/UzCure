"""Medication schedule — built by CODE from what the case writes, never authored by a model (owner rule MED-1:
"a medicine the case documents as current belongs to the patient, not to the author").

ASSESS copies each medicine as written (dose, route, frequency, clock times, course …, with the quote). This module
turns current/planned medicines into rows shaped exactly like the platform's `MedicationScheduleEntry`
(app/features/plan_generation/domain/entities.py), because approved rows become the patient's medicine list and drive
dose reminders (plan_writer -> PatientMedication -> medication_reminder_job). Therefore:
  * nothing is inferred: a field the case does not state stays empty and is listed for the doctor;
  * every dose number must appear in the quoted case text, every clock time too — otherwise it is dropped and flagged;
  * stopped medicines are not scheduled but are shown to the doctor.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

# platform vocabularies (entities.py MEDICATION_*)
ROUTES = ("oral", "sublingual", "buccal", "topical", "transdermal", "inhaled", "nasal", "ophthalmic", "otic", "rectal",
          "vaginal", "subcutaneous", "intramuscular", "intravenous", "other")
FORMS = ("tablet", "capsule", "solution", "suspension", "syrup", "drops", "powder", "injection", "patch", "cream",
         "ointment", "gel", "spray", "inhaler", "suppository", "other")
MEALS = ("before_food", "with_food", "after_food", "empty_stomach", "independent")
PERIODS = ("morning", "midday", "evening", "bedtime")
CASE_STATUS = ("current", "planned", "stopped", "unclear")
STATUS_MAP = {"current": "continue", "planned": "new", "unclear": "confirm"}  # -> platform MEDICATION_STATUSES

S, B = {"type": "string"}, {"type": "boolean"}
NS = {"type": ["string", "null"]}
NI = {"type": ["integer", "null"]}
NN = {"type": ["number", "null"]}


def nenum(*v: str) -> dict:
    return {"anyOf": [{"type": "string", "enum": list(v)}, {"type": "null"}]}


def _obj(props: dict) -> dict:
    return {"type": "object", "properties": props, "required": list(props), "additionalProperties": False}


# the risk type a medicine itself documents for this patient (codes from data/clinical_rules.json, owner decision
# 2026-11-21: clinical content is data); n16 dev 2026-11-21: insulin + gliclazide documented a hypoglycaemia risk that
# no FACT carried, so no precaution was required
_RISK_CODES = [r["code"] for r in json.loads((Path(__file__).resolve().parent / "data" / "clinical_rules.json")
                                             .read_text(encoding="utf-8"))["risk_types"]]
MED_SCHEMA = _obj({
    "name_as_written": S, "name_generic_en": S, "source_quote": S, "status_in_case": {"type": "string", "enum": list(CASE_STATUS)},
    "dose_text_en": NS, "dose_value": NN, "dose_unit": NS, "route": nenum(*ROUTES), "form": nenum(*FORMS),
    "frequency_text_en": NS, "doses_per_day": NI, "dose_times": {"type": "array", "items": S},
    "dose_periods": {"type": "array", "items": {"type": "string", "enum": list(PERIODS)}}, "as_needed": B,
    "max_doses_per_day": NI, "course_days": NI, "ongoing": B, "meal_relationship": nenum(*MEALS), "indication_en": NS,
    "safety_risk": {"type": "string", "enum": [*_RISK_CODES, "none"]},
})
ASSESS_RULES = """medications: EVERY medicine the case mentions, one row each, copied as written — never infer a dose,
unit, time, frequency, course or route the case does not state (null / [] / false when absent). name_as_written = the
name exactly as in the case; dose_times = only clock times written in the case (HH:MM); dose_periods only when the case
says morning/midday/evening/bedtime; status_in_case: current (taking now, or prescribed / ordered / назначен / tayinlangan - including a prescription the
case says was made after some check: that check already happened), planned (ONLY when the case says it will start
later or only if a condition not yet met is met), stopped, unclear;
ongoing = the case says long-term/continuous. safety_risk = the RISK TYPE (below) this medicine documents
for this patient by the condition the list names for it, else "none". source_quote = the exact words that state this medicine and its regimen."""

NUM = re.compile(r"\d+(?:(?:[.,]|[ \u00a0\u202f](?=\d{3}(?:\D|$)))\d+)*")
CLOCK = re.compile(r"^([01]?\d|2[0-3]):([0-5]\d)$")


def _nums(text: str, language: str | None = None) -> set[float]:
    """Ground whole numeric tokens using the source language, never a fragment.

    English commas group thousands; Russian/Uzbek commas are decimal marks.
    Without source language a comma remains decimal (conservative legacy behavior).
    A space groups only complete three-digit groups, including NBSP/narrow NBSP.
    """
    numbers = set()
    english = (language or "").lower().split("-")[0] == "en"
    for token in NUM.findall(text or ""):
        token = re.sub(r"[ \u00a0\u202f]", "", token)
        if english and re.fullmatch(r"\d{1,3}(?:,\d{3})+(?:\.\d+)?", token):
            token = token.replace(",", "")
        elif "," in token and "." in token:
            continue  # no safe interpretation for this source language
        else:
            token = token.replace(",", ".")
        try:
            numbers.add(float(token))
        except ValueError:
            continue  # malformed/mixed grouping is not numeric evidence
    return numbers


_NUM_WORD = {"two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "ten": 10, "fourteen": 14}


def interval_days(frequency_en: str | None) -> int | None:
    """The dosing interval in days the record states, for a cadence that is NOT daily (platform interval_days: 2 =
    every other day). DrMaruf's audit 2026-11-22, patient 215: 'ferrous sulfate 325 mg every other day' was kept as text
    with interval_days null, so a reminder could not follow it. A daily or 'N times a week' cadence, or anything not
    stated as a fixed interval, stays None (the platform keeps the text)."""
    t = (frequency_en or "").lower()
    if not t or re.search(r"\b(\d+|two|three|four|five|six)\s*(times|x)\b|\btwice\b|\bthrice\b", t):
        return None
    if re.search(r"\bevery other day\b|\balternate days?\b|\bevery second day\b", t):
        return 2
    m = re.search(r"\bevery (\d+|two|three|four|five|six|seven|ten|fourteen) days?\b", t)
    if m:
        n = int(m.group(1)) if m.group(1).isdigit() else _NUM_WORD[m.group(1)]
        return n if 2 <= n <= 366 else None
    m = re.search(r"\bevery (\d+|two|three|four) weeks?\b", t)
    if m:
        n = 7 * (int(m.group(1)) if m.group(1).isdigit() else _NUM_WORD[m.group(1)])
        return n if n <= 366 else None
    if re.search(r"\b(once (a|per|every) week|weekly|every week)\b", t):
        return 7
    return None


# ---- does the case's frequency wording say anything the structured schedule does not? ---------------------------
# Production 2026-11-23 (job 29749dfa, 9 of 9 medicine rows): the adapter copied frequency_text_en into the row's
# `instructions` beside the structured values, and the platform renders its schedule line from those values, so the
# doctor read every frequency twice ("twice daily" over "2 times a day", "in the evening" over "evening, once a day").
# The wording is passed on only when it states something the rendered line does not. It is decided here, on the
# English text ASSESS wrote, by a closed grammar: a phrase this grammar does not know is information and is kept
# ("one cycle every 21 days", "as needed every 12 hours", "for pain, up to three times daily").
_COUNT_WORD = {"once": 1, "one": 1, "twice": 2, "two": 2, "thrice": 3, "three": 3, "four": 4, "five": 5, "six": 6,
               "seven": 7, "eight": 8, "nine": 9, "ten": 10, "eleven": 11, "twelve": 12, "fourteen": 14}
_N = r"(\d{1,3}|" + "|".join(_COUNT_WORD) + r")"
_TIMES = rf"(?:(once|twice|thrice)|{_N}\s*(?:times?|x))"
_PER_DAY = r"\s*(?:(?:a|per|each|every)\s+day|/\s*day|daily)"
_FREQUENCY_GRAMMAR: tuple[tuple[re.Pattern, str], ...] = tuple((re.compile(p), kind) for p, kind in (
    (rf"\b(?:up to|at most|no more than|not more than|maximum(?: of)?|max\.?)\s+{_TIMES}{_PER_DAY}", "cap"),
    (rf"\b{_TIMES}{_PER_DAY}", "per_day"),
    (r"\b(?:as|when|if) (?:needed|required|necessary)\b|\bprn\b", "as_needed"),
    (r"\bevery other day\b|\bon alternate days\b|\balternate days\b|\bevery second day\b", "interval_2"),
    (rf"\bevery {_N} days\b", "interval_days"),
    (rf"\bevery {_N} weeks\b", "interval_weeks"),
    (r"\bonce (?:a|per|every) week\b|\b(?:once )?weekly\b|\bevery week\b", "interval_7"),
    (rf"\bfor {_N} days?\b", "course_days"),
    (rf"\bfor {_N} weeks?\b", "course_weeks"),
    (r"\b(every |each )?(?:in the )?mornings?\b", "morning"),
    # "at lunchtime" is a meal relation, not a time of day: it is not in this grammar, so it is kept.
    (r"\b(?:at )?(?:midday|noon)\b", "midday"),
    (r"\b(every |each )?(?:in the )?evenings?\b", "evening"),
    (r"\b(?:at bedtime|at bed time|before bed|before bedtime|before sleep|before going to bed|before going to sleep"
     r"|bedtime)\b", "bedtime"),
    (r"\b(?:long[- ]term|ongoing|continuously|continuous|indefinitely)\b", "open_course"),
    (r"\b(?:at )?([01]?\d|2[0-3]):([0-5]\d)\b", "clock"),
    (r"\b(?:daily|every day|each day)\b", "daily"),
))
# "then" is NOT filler: it orders two regimens ("morning for seven days then evening"), which a set of facts cannot
# say (Astra review 2026-11-23). It stays in the left-over words, so such a wording is kept.
_FREQUENCY_FILLER = re.compile(r"\b(?:and|take|taken|to be taken)\b|[\s,;.()]+")
# What one regimen states once. Stated twice ("twice daily for 7 days, twice daily for 7 days") the wording describes
# more than one regimen, whatever joins them, and is kept.
_ONCE_PER_REGIMEN = ("cap", "per_day", "interval", "course", "as_needed")


def _n(token: str) -> int:
    return int(token) if token.isdigit() else _COUNT_WORD[token]


def frequency_facts(frequency_en: str | None) -> tuple[set[tuple], str]:
    """(the schedule facts the English wording states, the words left over). A fact is (kind, value)."""
    text = " ".join((frequency_en or "").lower().split())
    facts: set[tuple] = set()
    stated: list[str] = []

    def take(kind: str):
        def put(m: re.Match) -> str:
            stated.append("course" if kind.startswith("course") or kind == "open_course" else
                          "interval" if kind.startswith("interval") else kind)
            if kind in ("cap", "per_day"):
                facts.add((kind, _COUNT_WORD[m.group(1)] if m.group(1) else _n(m.group(2))))
                if kind == "per_day":
                    facts.add(("daily", True))
            elif kind in ("interval_2", "interval_7"):
                facts.add(("interval_days", int(kind[-1])))
            elif kind in ("interval_days", "course_days"):
                facts.add((kind, _n(m.group(1))))
            elif kind in ("interval_weeks", "course_weeks"):
                facts.add((kind.replace("weeks", "days"), 7 * _n(m.group(1))))
            elif kind in PERIODS:
                facts.add(("period", kind))
                if m.lastindex and m.group(1):  # "every morning" also says every day
                    facts.add(("daily", True))
            elif kind == "clock":
                facts.add(("clock", f"{int(m.group(1)):02d}:{m.group(2)}"))
            else:
                facts.add((kind, True))
            return " "
        return put

    for pattern, kind in _FREQUENCY_GRAMMAR:
        text = pattern.sub(take(kind), text)
    left = _FREQUENCY_FILLER.sub("", text)
    if any(stated.count(kind) > 1 for kind in _ONCE_PER_REGIMEN):
        left += "<more than one regimen>"
    return facts, left


def rendered_schedule_facts(row: dict) -> set[tuple]:
    """The facts the platform's schedule line states for this row's structured values (the platform's
    application/schedule_labels.medication_schedule_line; tests/unit/test_v4_frequency_wording_parity.py holds the two
    together). A value the line does not print is not in this set, so wording that states it is kept."""
    def count(value, low: int, high: int) -> int | None:
        return value if isinstance(value, int) and not isinstance(value, bool) and low <= value <= high else None

    facts: set[tuple] = set()
    clocks = [t for t in row.get("dose_times") or [] if isinstance(t, str) and CLOCK.match(t.strip())]
    clocks = clocks if len(clocks) == len(row.get("dose_times") or []) else []
    cap = count(row.get("max_doses_per_day"), 1, 24)
    per_day = count(row.get("doses_per_day"), 1, 12) or (len(set(clocks)) or None)
    if row.get("as_needed") is True:
        facts.add(("as_needed", True))
        if cap is not None:
            facts.add(("cap", cap))
    else:
        interval = count(row.get("interval_days"), 1, 366)
        if not row.get("weekdays") and interval is not None and interval > 1:
            facts.add(("interval_days", interval))
        if per_day is not None:
            facts.update({("per_day", per_day), ("daily", True)} if not (interval and interval > 1)
                         else {("per_day", per_day)})
        elif interval == 1 and not row.get("weekdays"):
            facts.add(("daily", True))
        if cap is not None and cap != per_day:
            facts.add(("cap", cap))
    if clocks:
        facts.update(("clock", f"{int(c.split(':')[0]):02d}:{c.split(':')[1]}") for c in (t.strip() for t in clocks))
    else:
        facts.update(("period", p) for p in row.get("dose_periods") or [] if p in PERIODS)
    course = count(row.get("course_days"), 1, 3650)
    if course is not None:
        facts.add(("course_days", course))
    elif row.get("open_course") is True:
        facts.add(("open_course", True))
    return facts


def frequency_restates_schedule(frequency_en: str | None, row: dict) -> bool:
    """True only when every word of the wording is a schedule phrase whose fact the platform's rendered line already
    states for this row. Anything else - an unknown phrase, a fact the structure does not carry, no wording - is False:
    the wording is then passed on unchanged."""
    facts, leftover = frequency_facts(frequency_en)
    return bool(facts) and not leftover and facts <= rendered_schedule_facts(row)


# The one place a word may be added to a meal phrase without making it another statement: directly before its noun,
# and only a word that grammatically fits that noun ("before MAIN meals", "with EACH meal").
_MEAL_NOUN_QUALIFIERS = {"meals": ("main", "all", "principal"), "meal": ("each", "every", "main")}


def wording_states(wording_en: str | None, phrase_en: str | None) -> bool:
    """True only when the kept frequency wording IS the meal phrase (optionally led by "take"/"taken"): the same
    words, or the same words with one fitting qualifier directly before the noun "meal(s)" ("before main meals" states
    "before meals"; production 2026-11-23, job 83984edf: the row read "before main meals before meals"). It is a closed
    list of forms, not a grammar: any other wording - another word, a qualifier elsewhere, punctuation, a negation, an
    alternative, another clause - is a different statement and both texts are kept (Astra reviews 2026-11-23)."""
    phrase = (phrase_en or "").lower().split()
    # The leading clause decides: "before main meals, with individual adjustment" states "before meals" in its first
    # clause and keeps the rest (production 2026-11-23, job 7a8e6b70). Parentheses or a colon: not a plain clause.
    text = (wording_en or "").lower()
    if re.search(r"[():]", text):
        return False
    # Separator punctuation is optional in the live wording (job 1f75edf1).
    text = re.sub(r"\s+with individual(?:ized)? (?:adjustment|correction)\s*$", "", text) if not re.search(r"[,;]", text) else text
    clauses = re.split(r"[,;]", text, maxsplit=1)
    # Only the observed, non-temporal adjustment suffix is understood here. A later
    # clause may negate or replace the meal instruction; keep both in that case.
    if len(clauses) > 1 and not re.fullmatch(
        r"\s*with individual(?:ized)? (?:adjustment|correction)\s*", clauses[1]
    ):
        return False
    words = clauses[0].split()
    if not phrase or not words:
        return False
    if words[0] in ("take", "taken"):
        words = words[1:]
    if words == phrase:
        return True
    return any(words == [*phrase[:-1], qualifier, phrase[-1]] for qualifier in _MEAL_NOUN_QUALIFIERS.get(phrase[-1], ()))


def superseded_ids(meds: list[dict]) -> dict[str, str]:
    """A medicine the case mentions more than once is scheduled once (final PMC measurement 2026-11-22, f03: carbimazole
    twice and levothyroxine 50 mcg 'unclear' beside the current 88 mcg). For one generic name: an 'unclear' mention is
    superseded by a current or planned one; of several 'unclear' mentions only the last (the case's latest state) is
    kept. Two current mentions are both kept (a split dose is legitimate). Returns {superseded id: the id kept}."""
    by_name: dict[str, list[dict]] = {}
    for m in meds:
        key = (m.get("name_generic_en") or m.get("name_as_written") or "").strip().casefold()
        if key and m.get("status_in_case") != "stopped":
            by_name.setdefault(key, []).append(m)
    out = {}
    for group in by_name.values():
        live = [m for m in group if m["status_in_case"] in ("current", "planned")]
        unclear = [m for m in group if m["status_in_case"] == "unclear"]
        keep = live[-1] if live else (unclear[-1] if unclear else None)
        for m in unclear:
            if keep is not None and m is not keep:
                out[m["id"]] = keep["id"]
    return out


def build_schedule(meds: list[dict], input_language: str | None = None) -> tuple[list[dict], list[dict]]:
    """Rows in the platform's MedicationScheduleEntry shape + review items for the doctor."""
    rows, review = [], []
    superseded = superseded_ids(meds)
    for m in meds:
        mid, name = m["id"], m["name_as_written"] or m["name_generic_en"]
        if mid in superseded:
            review.append({"kind": "medication_superseded", "ref": mid, "target": name,
                           "text": f"a later mention of the same medicine ({superseded[mid]}) is scheduled instead",
                           "action": "doctor_confirm"})
            continue
        if m["status_in_case"] == "stopped":
            review.append({"kind": "medication_stopped", "ref": mid, "target": name,
                           "text": "documented as stopped — not scheduled", "action": "doctor_confirm"})
            continue
        quote_nums = _nums(m["source_quote"], input_language)
        flags = []
        dose_value, dose_text = m["dose_value"], m["dose_text_en"] or ""
        bad_value = dose_value is not None and float(dose_value) not in quote_nums
        bad_text = bool(dose_text) and bool(_nums(dose_text, "en") - quote_nums)
        if bad_value or bad_text:
            flags.append(f"dose '{dose_text or dose_value}' is not written in the case — not scheduled")
            dose_value, dose_text = None, ""
        times = []
        for t in m["dose_times"]:
            c = CLOCK.match(t.strip())
            # whole clock only: "8:00" must not match inside "18:00" (a wrong reminder time reaches the patient)
            if c and re.search(rf"(?<![\d:.])0?{int(c.group(1))}[:.]{c.group(2)}(?![\d])", m["source_quote"]):
                times.append(f"{int(c.group(1)):02d}:{c.group(2)}")
            else:
                flags.append(f"clock time '{t}' is not written in the case")
        missing = [f for f, v in (("dose", dose_text or dose_value), ("frequency", m["frequency_text_en"] or m["as_needed"]))
                   if not v]
        row = {
            "time": ", ".join(times or m["dose_periods"]), "medication": name, "dose": dose_text,
            "instructions": "", "duration": f"{m['course_days']} days" if m["course_days"] else "",
            "frequency": m["frequency_text_en"] or "", "dose_times": times, "dose_periods": list(m["dose_periods"]),
            "doses_per_day": m["doses_per_day"], "interval_days": interval_days(m["frequency_text_en"]), "weekdays": [],
            "as_needed": bool(m["as_needed"]),
            "max_doses_per_day": m["max_doses_per_day"], "course_days": m["course_days"],
            "open_course": bool(m["ongoing"]) and not m["course_days"], "notes": "", "generic_name": m["name_generic_en"],
            "brand": None, "dose_value": dose_value, "dose_unit": m["dose_unit"] if dose_value is not None else None,
            "route": m["route"], "form": m["form"], "meal_relationship": m["meal_relationship"], "start_date": None,
            "end_date": None, "indication": m["indication_en"], "monitoring": None, "interaction_note": None,
            "status": STATUS_MAP.get(m["status_in_case"], "confirm"), "doctor_note": None,
            "source": {"fact_id": mid, "quote": m["source_quote"]}, "needs_review": bool(flags or missing)}
        rows.append(row)
        if missing:
            review.append({"kind": "medication_incomplete", "ref": mid, "target": name,
                           "text": "the case does not state: " + ", ".join(missing), "action": "doctor_complete"})
        for f in flags:
            review.append({"kind": "medication_check", "ref": mid, "target": name, "text": f, "action": "doctor_confirm"})
        if m["status_in_case"] == "unclear":
            review.append({"kind": "medication_check", "ref": mid, "target": name,
                           "text": "whether the patient still takes it is unclear", "action": "doctor_confirm"})
    return rows, review
