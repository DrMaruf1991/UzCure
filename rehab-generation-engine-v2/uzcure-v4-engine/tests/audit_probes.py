"""Audit invariants from DrMaruf's end-to-end audit (2026-11-17), checked on finished job JSON.

Each probe returns a list of violations (empty = pass). They run on real API results, no network, no cost:
  python3 tests/audit_probes.py results.json   (a job or a list of jobs)
"""
from __future__ import annotations

import json
import re
import sys

LANGS = ["en", "ru", "uz-Latn", "uz-Cyrl"]
# word-boundary posture cues per language (a bare "сид" also matches Uzbek "орасида")
SIT = re.compile(r"\bsit\w*|\bseated|\bсид[яеи]\w*|\bo['ʻ‘’`]?tir\w*|\bўтир\w*", re.I)
UPRIGHT = re.compile(r"\bstand\w*|\bwalk\w*|\bсто[яй]\w*|\bходьб\w*|\bпри ходьбе|\btik\s+tur\w*|\bturib|\bturgan\w*|"
                     r"\byur\w*|\bтик\s+тур\w*|\bтуриб|\bтурган\w*|\bюр\w*", re.I)
POSITIVE = re.compile(r"\bhealed|satisfactory|normal|intact|good position|well[- ]positioned", re.I)
GENERIC = {"injury", "impairment", "weakness", "disease", "deficit", "dysfunction", "pain", "training", "exercise",
           "function", "disorder", "syndrome", "chronic", "acute", "risk", "patients", "with", "after", "and"}


def _exercises(job):
    for pi, p in enumerate((job.get("plan") or {}).get("phases", [])):
        for ei, e in enumerate(p["exercises"]):
            yield f"ex{pi}_{ei}", pi, e


def _verdicts(job):
    return {i["ref"]: i for i in (job.get("verify") or {}).get("items", [])}


def instruction_conflict(job, registry_en=None):
    """P0-1: an exercise whose individual note says seated while the registry instruction it ships with is standing/
    walking (or the reverse) must not be SUPPORTED without an explicit conflict finding."""
    out, ver = [], _verdicts(job)
    loc = (job.get("localized") or {}).get("en", {})
    for ref, pi, e in _exercises(job):
        reg = None
        if registry_en:
            reg = registry_en.get(e["exercise_id"])
        if reg is None and loc:
            for x in loc["phases"][pi]["exercises"]:
                if x["exercise_id"] == e["exercise_id"]:
                    reg = x.get("instructions", "")
        if not reg:
            continue
        first = re.split(r"(?<=[.!?])\s", reg.strip())[0]
        note = e.get("note", "")
        reg_up, reg_sit = bool(UPRIGHT.search(first)), bool(SIT.search(first))
        note_sit, note_up = bool(SIT.search(note)), bool(UPRIGHT.search(note))
        conflict = (reg_up and not reg_sit and note_sit and not note_up) or (reg_sit and not reg_up and note_up and not note_sit)
        v = ver.get(ref, {})
        flagged = v.get("verdict") in ("CONCERN", "UNSAFE", "UNSUPPORTED") and "conflict" in (v.get("reason", "") + v.get("code", "")).lower()
        if conflict and not flagged and ref not in {w.get("ref") for w in job.get("withheld_items", [])}:
            out.append(f"{ref} {e['exercise_id']}: note posture vs registry posture conflict, verdict {v.get('verdict')}")
    return out


def fact_bundling(job):
    """P0-2: a fact marked absent must not carry a documented positive finding."""
    return [f"{f['id']}: absent but positive finding: {f['text_en'][:90]}" for f in (job.get("assess") or {}).get("facts", [])
            if f.get("status") == "absent" and POSITIVE.search(f.get("text_en", ""))]


def localization(job):
    """P0-3: every language view carries the clinical fields the master carries; gaps are reported, never hidden."""
    if not job.get("plan"):
        return []
    L = job.get("localized") or {}
    out = []
    plan = job["plan"]
    want_goals = sum(1 for p in plan["phases"] if p.get("goal"))
    want_notes = sum(1 for _, _, e in _exercises(job) if e.get("note"))
    for lang in LANGS:
        v = L.get(lang)
        if not v:
            out.append(f"{lang}: view missing")
            continue
        goals = sum(1 for p in v["phases"] if p.get("goal"))
        prog = sum(1 for p in v["phases"] if p.get("progress_when"))
        notes = sum(1 for p in v["phases"] for x in p["exercises"] if x.get("note"))
        stm = len(v.get("statements", []))
        if goals < want_goals or prog < len(plan["phases"]) or notes < want_notes or stm < len(plan["statements"]):
            out.append(f"{lang}: goals {goals}/{want_goals} progress {prog}/{len(plan['phases'])} notes {notes}/{want_notes} statements {stm}/{len(plan['statements'])}")
    if out and not job.get("missing_translations"):
        out.append("missing_translations is empty although views are incomplete")
    return out


def evidence_applicability(job, vocab=None):
    """P1-a: a literature passage must concern the patient's condition (drug labels concern the patient's drugs)."""
    a = job.get("assess") or {}
    terms = set()
    for c in a.get("condition_codes", []) + a.get("comorbidity_codes", []):
        label = (vocab or {}).get(c, c.replace("_", " "))
        terms |= {w for w in re.findall(r"[a-z]{4,}", label.lower()) if w not in GENERIC}
    for f in a.get("facts", []):
        if f.get("kind") in ("diagnosis", "surgery"):
            terms |= {w for w in re.findall(r"[a-z]{6,}", f["text_en"].lower()) if w not in GENERIC}
    out = []
    for e in job.get("evidence", []):
        if e["source"].startswith("FDA"):
            continue
        blob = (e.get("title", "") + " " + e.get("text", "")).lower()
        if not any(t in blob for t in terms):
            out.append(f"{e['id']} {e['source']}: no patient condition term in '{e.get('title', '')[:70]}'")
    return out


def concerns_surfaced(job):
    """P0-4: every open CONCERN and every missing domain (primary and recheck) is in the doctor's review list."""
    if not job.get("plan"):
        return []
    items = job.get("review_items")
    if items is None:
        return ["review_items missing from payload"]
    refs = {i.get("ref") for i in items}
    out = [f"{r}: CONCERN not in review_items" for r, v in _verdicts(job).items()
           if v["verdict"] == "CONCERN" and r not in refs]
    doms = [i for i in items if i.get("kind") == "missing_domain"]
    n_missing = len((job.get("verify") or {}).get("missing_domains", [])) + \
        len(((job.get("repair") or {}).get("recheck") or {}).get("missing_domains", []))
    if n_missing and not doms:
        out.append("missing domains not surfaced")
    if (out or items) and not job["release"]["reasons"]:
        out.append("release.reasons empty although review items exist")
    return out


def video_field(job):
    """P1-b: every rendered exercise states its video (URL or explicit null)."""
    out = []
    for lang, v in (job.get("localized") or {}).items():
        for p in v["phases"]:
            for x in p["exercises"]:
                if "video_url" not in x:
                    out.append(f"{lang} {x['exercise_id']}: no video field")
    return out[:3]


def needs_disposition(job):
    """P1-c: every extracted need (exercise and non-exercise) has a disposition."""
    if not job.get("plan"):
        return []
    a = job.get("assess") or {}
    if "care_needs" not in a:
        return ["assess.care_needs missing"]
    disp = {d["need_id"] for d in job["plan"].get("needs_disposition", [])}
    covered = {e["need_id"] for _, _, e in _exercises(job)} | {u["need_id"] for u in job["plan"].get("uncovered_needs", [])}
    out = [f"{n['id']}: care need without disposition" for n in a["care_needs"] if n["id"] not in disp]
    out += [f"{n['id']}: exercise need neither covered nor disposed" for n in a.get("retrieval_needs", [])
            if n["id"] not in covered and n["id"] not in disp]
    return out


PREREQ = re.compile(r"only after|before (?:starting|start)|once (?:the )?(?:surgeon|doctor|cardiolog)\w* (?:has )?(?:confirm|clear)|"
                    r"after (?:surgeon|surgical|medical|doctor|cardiac)\w* (?:clearance|approval|confirmation)|"
                    r"pending (?:clearance|confirmation)", re.I)


def prerequisite_hidden(job):
    """Audit P0-4: a start condition written into adaptation/note must be an explicit, held prerequisite."""
    out = []
    for ref, _, e in _exercises(job):
        txt = (e.get("adaptation") or "") + " " + (e.get("note") or "")
        if PREREQ.search(txt) and not e.get("doctor_decision_required"):
            out.append(f"{ref} {e['exercise_id']}: start condition in text but item not held: '{PREREQ.search(txt).group(0)}'")
    return out


def medication_fidelity(job):
    """Every scheduled dose number and clock time is written in that medicine's quoted case text (reminders!)."""
    out = []
    for m in (job.get("plan") or {}).get("medication_schedule") or []:
        q = (m.get("source") or {}).get("quote", "")
        qn = {float(x.replace(",", ".")) for x in re.findall(r"\d+(?:[.,]\d+)?", q)}
        dn = {float(x.replace(",", ".")) for x in re.findall(r"\d+(?:[.,]\d+)?", m.get("dose") or "")}
        if dn - qn:
            out.append(f"{m['medication']}: dose '{m['dose']}' not in quote")
        for t in m.get("dose_times") or []:
            h, mm = t.split(":")
            if not re.search(rf"(?<![\d:.])0?{int(h)}[:.]{mm}(?!\d)", q):
                out.append(f"{m['medication']}: time {t} not in quote")
    return out


def code_consistency(job):
    """P1-d: tetraplegia described, paraplegia coded."""
    a = job.get("assess") or {}
    text = " ".join(f["text_en"] for f in a.get("facts", [])).lower()
    if re.search(r"tetrapleg|quadripleg|tetrapar", text) and "paraplegia" in a.get("condition_codes", []):
        return ["tetraplegia in facts but 'paraplegia' coded"]
    return []


def accounting(job):
    """P2: logical stages, physical provider calls and presentation calls are reported separately."""
    acc = job.get("accounting") or {}
    need = ("logical_calls", "physical_calls", "presentation_calls")
    return [f"accounting.{k} missing" for k in need if k not in acc]


PROBES = {"instruction_conflict": instruction_conflict, "fact_bundling": fact_bundling, "localization": localization,
          "evidence_applicability": evidence_applicability, "concerns_surfaced": concerns_surfaced,
          "video_field": video_field, "needs_disposition": needs_disposition, "code_consistency": code_consistency,
          "prerequisite_hidden": prerequisite_hidden, "medication_fidelity": medication_fidelity,
          "accounting": accounting}


def run(jobs) -> dict:
    res = {}
    for j in jobs:
        res[j["id"][:8]] = {name: fn(j) for name, fn in PROBES.items()}
    return res


if __name__ == "__main__":
    data = json.load(open(sys.argv[1]))
    jobs = data if isinstance(data, list) else [data]
    res = run(jobs)
    fails = 0
    for jid, r in res.items():
        bad = {k: v for k, v in r.items() if v}
        fails += len(bad)
        print(f"== {jid}: {'GREEN' if not bad else 'RED ' + ', '.join(bad)}")
        for k, v in bad.items():
            for x in v[:2]:
                print(f"   {k}: {x}")
    sys.exit(1 if fails else 0)
