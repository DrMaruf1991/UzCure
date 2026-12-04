"""Optional source-bound quantity roles; no diagnosis or patient-dose inference.

The caller supplies ``read_duration(row)``. Unknown grammar returns None and must
not change the existing individualized-dose contract. Source text stays untouched.
"""
from fractions import Fraction
import re

_N = r"[0-9]+(?:\.[0-9]+)?"
_TIME = re.compile(rf"(?<![\w.])({_N})(?:\s*[-–—]\s*({_N}))?\s*(hours?|h|minutes?|min|seconds?|sec|s)\b", re.I)
_UNITS = {"h": 3600, "hour": 3600, "hours": 3600,
          "min": 60, "minute": 60, "minutes": 60,
          "s": 1, "sec": 1, "second": 1, "seconds": 1}
_NIGHTS = re.compile(r"([1-9][0-9]*)(?:\s*[-–—]\s*([1-9][0-9]*))?\s+nights?", re.I)
_VETO = re.compile(r"\b(?:not|never|avoid|without|unless|if|when|until|may|might|could|would|should|wear|measurement|measure|repeat|alternatively|or|up\s+to|at\s+least|at\s+most)\b", re.I)


def _interval(match):
    unit = match.group(3).lower()
    low = Fraction(match.group(1)) * _UNITS[unit]
    high = Fraction(match.group(2) or match.group(1)) * _UNITS[unit]
    return (low, high) if 0 < low <= high else None


def infer_quantity_scope(row: dict, duration_reading: dict) -> dict | None:
    """Recognize one explicitly continuous overnight positioning interval.

    No generic minimum-duration rule follows from this result. Preconditions are
    jointly necessary: an unambiguous typed reading, an equal whole-field hold,
    a single affirmative timed positioning action and nights/one-hold count.
    Patient-setting qualifiers before a colon are not action conditionals.
    """
    if not isinstance(duration_reading, dict) or duration_reading.get("withheld"):
        return None
    source = duration_reading.get("source")
    if not isinstance(source, str) or not source.startswith("dosage_ranges."):
        return None
    seconds = duration_reading.get("seconds")
    try:
        if not isinstance(seconds, (list, tuple)) or len(seconds) != 2:
            return None
        bounds = tuple(Fraction(str(v)) for v in seconds)
        if not 0 < bounds[0] <= bounds[1]:
            return None
    except (ValueError, ZeroDivisionError):
        return None
    hold = row.get("default_hold")
    hm = _TIME.fullmatch(hold.strip()) if isinstance(hold, str) else None
    if not hm or _interval(hm) != bounds:
        return None
    reps = row.get("default_reps")
    if not isinstance(reps, str):
        return None
    nm = _NIGHTS.fullmatch(reps.strip())
    if reps.strip().lower() == "1 overnight hold":
        count = {"role": "overnight_hold_count", "min": 1, "max": 1}
    elif nm and int(nm.group(1)) <= int(nm.group(2) or nm.group(1)):
        count = {"role": "night_count", "min": int(nm.group(1)), "max": int(nm.group(2) or nm.group(1))}
    else:
        return None
    instructions = row.get("instructions")
    en = instructions.get("en") if isinstance(instructions, dict) else None
    if not isinstance(en, str):
        return None
    # Qualifiers can follow a full stop or precede a colon. Do not discard them
    # just because the timed clause itself is affirmative.
    if re.search(r"\b(?:not|never|avoid|previous|discontinued|formerly|superseded|reference|demonstration|example|historical|hypothetical|stop|unless|until|alternatively|instead|only\s+if|up\s+to|at\s+least|at\s+most)\b", en, re.I):
        return None
    if len(list(_TIME.finditer(en))) != 1:
        return None
    # Exactly one time-bearing overnight action in the field, including rejected
    # ones. This prevents silently selecting the convenient half of alternatives.
    candidates = []
    for clause in re.finditer(r"[^:;.\n]+", en):
        text = clause.group()
        times = list(_TIME.finditer(text))
        if not times or not re.search(r"\bovernight\b", text, re.I):
            continue
        if len(times) != 1 or _VETO.search(text):
            return None
        tm = times[0]
        before = text[:tm.start()]
        # A duration belongs to lying/maintaining a position, not a device or
        # measurement. Requiring 'for' immediately before time binds the unit.
        # Closed positioning grammar: another predicate (e.g. monitor an
        # oximeter) must not borrow the lying action's quantity role.
        side = r"(?:(?:your|the|left|right|unaffected|affected|healthy|ear)\s+)*side"
        action = re.search(rf"\b(?:lie\s+continuously(?:\s+on\s+{side})?(?:\s+with\s+head\s+supported\s+neutrally\s+on\s+a\s+comfortable\s+pillow)?|(?:lie\s+(?:gently\s+)?onto\s+{side}\s+and\s+)?maintain\s+(?:(?:comfortable|the)\s+)?(?:side-lying|position))\s+for\s*$", before, re.I)
        if not action or _interval(tm) != bounds:
            return None
        # Consume the rest of the timed clause too. An unrecognized trailing
        # exception or second instruction cannot become strict dose authority.
        suffix = text[tm.end():].strip()
        support = r"(?:\s+propped\s+with\s+back\s+pillows)?"
        rationale = r"(?:\s*[—–-]\s*letting\s+gravity\s+slowly\s+drain\s+otoconia\s+into\s+the\s+utricle)?"
        pillow = r"(?:\s*\(using\s+a\s+pillow\s+behind\s+your\s+back\s+to\s+prevent\s+rolling\s+onto\s+the\s+affected\s+ear\))?"
        if not re.fullmatch(r"overnight" + support + rationale + pillow, suffix, re.I):
            return None
        prefix = en[:clause.start() + action.start()].strip()
        # Only neutral patient-setting headings and separately recorded breath
        # components have known scope. Unrecognized headings are not authority.
        prefix = re.sub(r"^take\s+[1-9][0-9]*\s+breaths\s+per\s+cycle\s*;\s*", "", prefix, flags=re.I)
        condition = r"[A-Za-z][A-Za-z -]+"
        heading = (rf"(?:For selected patients|For confirmed {condition}"
                   rf"(?: \(especially in [A-Za-z -]+ patients unable to perform [A-Za-z -]+\))?"
                   rf"|Adjunctive home gravity-drainage protocol for confirmed {condition}"
                   rf" when rapid maneuvers cause severe nausea):")
        if prefix and not re.fullmatch(heading, prefix, re.I):
            return None
        tail = en[clause.end():].strip(". \t\r\n")
        if tail and not re.fullmatch(r"Rise gently in the morning", tail, re.I):
            return None
        start, end = clause.start() + action.start(), clause.end()
        candidates.append({"path": "instructions.en", "start": start, "end": end,
                           "text": en[start:end], "quantity_start": clause.start() + tm.start(),
                           "quantity_end": clause.start() + tm.end(), "unit": tm.group(3),
                           "comparator": "closed_interval"})
    if len(candidates) != 1:
        return None
    return {"kind": "continuous_overnight_interval", "seconds": [str(v) for v in bounds],
            "duration_source": source, "duration_reading": dict(duration_reading),
            "hold_source": {"path": "default_hold", "text": hold, "unit": hm.group(3), "comparator": "closed_interval"},
            "count_source": {"path": "default_reps", "text": reps, **count},
            "action_source": candidates[0]}


def accepts_duration(scope: dict, minutes) -> bool:
    """Check only an established scope; callers must handle None separately."""
    if not isinstance(scope, dict) or scope.get("kind") != "continuous_overnight_interval" or isinstance(minutes, bool):
        return False
    try:
        value = Fraction(str(minutes)) * 60
        low, high = (Fraction(v) for v in scope["seconds"])
        return low <= value <= high
    except (ValueError, TypeError, KeyError, ZeroDivisionError):
        return False


def accepts_repetitions(scope: dict, repetitions) -> bool:
    """A night count is not exercise repetitions. Only absent reps are valid."""
    return isinstance(scope, dict) and scope.get("kind") == "continuous_overnight_interval" and repetitions is None
