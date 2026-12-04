"""Registry dose normalization (code only, no LLM, no guessing) -> `dose_v1` per row.

Copied from the lab (lab/dataset/normalize.py, measured 2026-11-17). A value is filled only when the registry row
states it; unparsed -> null + pattern "unknown". A dose object shared verbatim by >=20 rows across >=5 specialties
is a fill-in template ("template_suspect") and is never offered as an exercise-specific range.
"""
from __future__ import annotations

import json
import re
from collections import defaultdict

# A dose object shared verbatim by many rows across many specialties is a fill-in template, not a prescription.
TEMPLATE_MIN_ROWS = 20
TEMPLATE_MIN_SPECIALTIES = 5

_R = r"(\d+(?:\.\d+)?)(?:\s*[-–]\s*(\d+(?:\.\d+)?))?"


def rng(a, b=None) -> list[float] | None:
    if a is None:
        return None
    lo = float(a)
    hi = float(b) if b is not None else lo
    lo, hi = min(lo, hi), max(lo, hi)
    return [int(x) if x == int(x) else x for x in (lo, hi)]


def parse_frequency(raw: str | None) -> dict:
    s = (raw or "").strip()
    out = {"pattern": "unknown", "sessions_per_day": None, "days_per_week": None, "weeks": None,
           "trigger": None, "raw": s or None}
    if not s or s.lower() in ("na", "progressive"):
        return out
    t = s.lower().replace("_", " ")

    m = re.search(r"for\s+" + _R + r"\s*\+?\s*weeks?", t) or re.search(r"over\s+" + _R + r"\s*weeks?", t)
    if m:
        out["weeks"] = rng(m.group(1), m.group(2))

    # per-day counts
    m = re.search(_R + r"\s*(?:x|×|times)\s*(?:/|per\s*|a\s*)?\s*(?:day|daily)\b", t)
    if m:
        out["sessions_per_day"] = rng(m.group(1), m.group(2))
        out["days_per_week"] = [7, 7]
    elif re.match(r"^(daily|1x daily|once daily|nightly routine|daily application|daily habits|daily as tolerated|"
                  r"daily as desired|daily initially|daily progression)\b", t) or re.match(r"^daily\b", t):
        out["sessions_per_day"] = [1, 1]
        out["days_per_week"] = [7, 7]
    elif re.match(r"^(twice daily|2x/day)", t):
        out["sessions_per_day"] = [2, 2]
        out["days_per_week"] = [7, 7]
    elif re.search(r"multiple (times )?daily|multiple times daily", t):
        out["days_per_week"] = [7, 7]  # count not stated -> sessions_per_day stays null
    elif re.match(r"^(nightly|evening daily)\b", t):  # v1260-fix: once per night
        out["sessions_per_day"] = [1, 1]
        out["days_per_week"] = [7, 7]
    m = re.search(_R + r"\s*(?:x|×|times)\s*/\s*workday\b", t)  # v1260-fix: '3x/workday'
    if m and not out["sessions_per_day"]:
        out["sessions_per_day"] = rng(m.group(1), m.group(2))
        out["days_per_week"] = [5, 5]
    if not out["sessions_per_day"] and not out["days_per_week"] and re.match(r"^first\s+" + _R + r"\s*(hours?|days?)\b", t):
        out["pattern"] = "protocol"  # v1260-fix: time-limited acute protocol, counts not invented
        out["trigger"] = s
        return out
    # interval-based (hourly etc.) -> continuous/event-like, counts not invented
    if re.search(r"hourly|every\s+(\d+(-\d+)?\s*)?(hours?|minutes?|min)\b|every hour|q2h", t) and not out["sessions_per_day"]:
        out["pattern"] = "continuous"
        out["trigger"] = s
        out["days_per_week"] = [7, 7]
        return out

    # per-week counts (only if not already per day, or explicit second clause "2x/day, 5x/week")
    m = re.search(_R + r"\s*(?:x|×|times|days?)\s*(?:/|per\s*|a\s*)?\s*(?:week|weekly|wk)\b", t)
    if m:
        out["days_per_week"] = rng(m.group(1), m.group(2))
        if out["sessions_per_day"] is None:
            out["sessions_per_day"] = [1, 1]
    elif re.match(r"^weekly\b", t) and out["days_per_week"] is None:
        out["days_per_week"] = [1, 1]
        out["sessions_per_day"] = [1, 1]
    elif re.match(r"^every other day", t):
        out["days_per_week"] = [3, 4]
        out["sessions_per_day"] = [1, 1]
    elif re.match(r"^most days", t):
        out["days_per_week"] = [4, 6]
        out["sessions_per_day"] = [1, 1]

    if out["sessions_per_day"] or out["days_per_week"]:
        out["pattern"] = "scheduled"
        return out

    if re.search(r"as needed|as_needed|prn|reapply", t):
        out["pattern"] = "prn"
    elif re.search(r"continuous|ongoing|all day|throughout|24/7|all waking|hours?/day|every awake|"
                   r"continuous awareness|apply during all", t):
        out["pattern"] = "continuous"
    elif re.search(r"\bevery\b|\beach\b|\bwith\b|\bafter\b|\bbefore\b|\bduring\b|\buntil\b|all meals|practice with", t):
        out["pattern"] = "event"
        out["trigger"] = s
    elif re.search(r"per |protocol|risk assessment|specialist|as scheduled|sessions?\b|assessment|diagnostic|"
                   r"monitoring|review|booster|stage", t):
        out["pattern"] = "protocol"
        out["trigger"] = s
    return out


def num_range(d: dict, lo_key: str, hi_key: str | None = None, flat_key: str | None = None):
    lo = d.get(lo_key)
    hi = d.get(hi_key) if hi_key else None
    if lo is not None and isinstance(lo, (int, float)):
        return rng(lo, hi if isinstance(hi, (int, float)) else None)
    if flat_key is not None:
        v = d.get(flat_key)
        if isinstance(v, (int, float)):
            return rng(v)
        if isinstance(v, str):
            m = re.fullmatch(r"\s*" + _R + r"\s*", v)
            if m:
                return rng(m.group(1), m.group(2))
    return None


def time_from_text(v) -> list | None:
    """'20-30 min session', '30-60 seconds' -> minutes."""
    if not isinstance(v, str):
        return None
    m = re.search(_R + r"\s*(min|minutes|sec|seconds|s)\b", v.lower())
    if not m:
        return None
    r = rng(m.group(1), m.group(2))
    if m.group(3).startswith("s"):
        r = [round(x / 60, 2) for x in r]
    return r


_STRICT_COUNT = re.compile(r"^\s*" + _R + r"\s*(?:sets?|reps?|repetitions?|x)?\s*(?:(/|per|each)\s*(side|leg|arm|direction))?\s*$", re.I)
_STRICT_SECONDS = re.compile(r"^\s*(?:up to\s*)?" + _R + r"\s*(s|sec|secs|seconds?|min|mins|minutes?)?\s*(?:hold)?\s*$", re.I)


def strict_count(v):
    """'3', '2-3', '3 sets', '10-12 reps', '8/side', '10-12 reps/side' -> range. Anything else -> None (never guessed)."""
    if not isinstance(v, str):
        return rng(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else None
    m = _STRICT_COUNT.match(v)
    return rng(m.group(1), m.group(2)) if m else None


def strict_seconds(v):
    """'2 sec', '20-30 seconds', '60s', '30', 'up to 2 seconds', '1 min' -> seconds range. 'rest'/'per position'/free text -> None."""
    if not isinstance(v, str):
        return rng(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else None
    m = _STRICT_SECONDS.match(v)
    if not m:
        return None
    r = rng(m.group(1), m.group(2))
    if m.group(3) and m.group(3).lower().startswith("min"):
        r = [x * 60 for x in r]
    return r


def hold_range(d: dict, r: dict):
    """v1260-fix: read every hold key the registry actually stores (hold_min/max, hold_sec_*, hold_seconds_*, 'hold'),
    keep the reviewed min..max range, and only then fall back to a strictly-numeric default_hold."""
    for lo_k, hi_k in (("hold_min", "hold_max"), ("hold_sec_min", "hold_sec_max"), ("hold_seconds_min", "hold_seconds_max")):
        lo, hi = d.get(lo_k), d.get(hi_k)
        if isinstance(lo, (int, float)) and isinstance(hi, (int, float)) and not isinstance(lo, bool):
            return rng(lo, hi)
    legacy = num_range(d, "hold_max", None, "hold_seconds")
    if legacy:
        return legacy
    return strict_seconds(d.get("hold")) or strict_seconds(r.get("default_hold"))


def build_dose(r: dict, template_keys: set[str]) -> dict:
    d = r.get("dosage_ranges") or {}
    key = json.dumps(d, sort_keys=True)
    sets = num_range(d, "sets_min", "sets_max", "sets") or strict_count(d.get("sets")) or strict_count(r.get("default_sets"))
    reps = num_range(d, "reps_min", "reps_max", "reps")
    dur = num_range(d, "duration_min", "duration_max") or num_range(d, "duration_minutes") or \
        time_from_text(d.get("reps")) or time_from_text(r.get("default_reps"))
    if dur and reps and isinstance(d.get("reps"), str) and time_from_text(d.get("reps")):
        reps = None  # "30-60 seconds" is a time, not reps
    if not reps and not dur:
        reps = strict_count(d.get("reps")) or strict_count(r.get("default_reps"))
    hold = hold_range(d, r)
    if hold == [0, 0]:
        hold = None
    inten = None
    if isinstance(d.get("rpe_max"), (int, float)) and d["rpe_max"]:
        inten = {"scale": "Borg6-20" if d["rpe_max"] > 10 else "RPE0-10", "max": d["rpe_max"]}
    sched = parse_frequency(d.get("frequency") or r.get("default_frequency"))
    if sched["pattern"] == "unknown" and r.get("default_frequency") and r.get("default_frequency") != d.get("frequency"):
        alt = parse_frequency(r.get("default_frequency"))
        if alt["pattern"] != "unknown":
            sched = alt
    dtype = "time" if dur and not reps else "reps" if reps else "unknown"
    if dtype == "reps" and reps == [1, 1] and not sets:
        dtype = "task"

    if key in template_keys:
        quality = "template_suspect"
    elif dtype == "unknown" or sched["pattern"] == "unknown":
        quality = "incomplete" if (sets or reps or dur or sched["pattern"] != "unknown") else "unknown"
    elif sched["pattern"] == "scheduled" and not sched["days_per_week"]:
        quality = "incomplete"
    else:
        quality = "ok"
    return {"type": dtype, "sets": sets, "reps": reps, "duration_min": dur, "hold_s": hold, "intensity": inten,
            "schedule": sched, "quality": quality, "provenance": "code_normalized:v1"}


def find_templates(rows: list[dict]) -> dict[str, dict]:
    by = defaultdict(list)
    for r in rows:
        by[json.dumps(r.get("dosage_ranges") or {}, sort_keys=True)].append(r)
    out = {}
    for k, rs in by.items():
        specs = {x["specialty"] for x in rs}
        if len(rs) >= TEMPLATE_MIN_ROWS and len(specs) >= TEMPLATE_MIN_SPECIALTIES:
            out[k] = {"rows": len(rs), "specialties": len(specs)}
    return out


def normalize_rows(rows: list[dict]) -> list[dict]:
    """Return copies of the rows with `dose_v1` attached."""
    templates = set(find_templates(rows))
    out = []
    for r in rows:
        r = dict(r)
        r["dose_v1"] = build_dose(r, templates)
        out.append(r)
    return out
