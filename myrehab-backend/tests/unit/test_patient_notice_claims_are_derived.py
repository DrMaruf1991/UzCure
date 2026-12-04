"""Ratchet: a patient is told a care-team notice was sent only from the router's outcome.

ROOT (2026-10-08). ``notify()`` / ``route_sync`` return a failed or suppressed
notice in ``result["errors"]`` / ``channels_attempted`` and never raise for it.
The symptom endpoint ignored that result and always sent "Your doctor was
notified" (template severe_symptom_alert); daily feedback said "your care team
has been notified" before dispatching anything; /today feedback said "Your care
team will be notified" and dispatched nothing at all.

The one derivation is app/services/care_team_notice.py (delivered / inbox /
failed / unconfirmed, four-locale ``care_team_notice_<state>`` templates). This
ratchet refuses, in app code:

1. a patient-facing string literal claiming a notification ("notified",
   "уведомлён/а", "xabardor qilin...", "хабардор қилин..."), outside the
   template registry and an explicit list of non-patient strings;
2. a ``template_key=`` literal naming a template whose text claims a
   notification, or any literal ``care_team_notice_*`` key -- the outcome
   template is chosen only by ``CareTeamNotice.template_key``.
"""
from __future__ import annotations

import ast
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCANNED = ("app/api", "app/services")
CLAIM = re.compile(
    r"\bnotified\b|уведомл[её]н[аы]?\b|получил[аи]? информацию|xabardor(?: qilin|\.)|хабардор(?: қилин|\.)", re.IGNORECASE
)
EXEMPT_FILES = {
    "app/services/notification_templates.py",  # the registry itself: rule 2 governs its use
    "app/services/care_team_notice.py",  # the one derivation
}
# Strings that match the pattern but are not told to a patient (exact literal).
NOT_PATIENT_FACING = {
    ("app/services/notification_jobs.py", " doctors notified"),  # operator log line
}


def _docstrings(tree):
    nodes = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            body = getattr(node, "body", [])
            if body and isinstance(body[0], ast.Expr) and isinstance(body[0].value, ast.Constant):
                nodes.add(body[0].value)
    return nodes


def _files():
    for base in SCANNED:
        for path in sorted((ROOT / base).rglob("*.py")):
            yield path.relative_to(ROOT).as_posix(), ast.parse(path.read_text(encoding="utf-8"))


def _claiming_templates():
    from app.services.notification_templates import TEMPLATES

    return {
        key for key, entry in TEMPLATES.items()
        if any(CLAIM.search(text or "") for part in entry.values() for text in part.values())
    }


def test_no_patient_facing_string_claims_a_notification():
    offenders = []
    for rel, tree in _files():
        if rel in EXEMPT_FILES:
            continue
        docs = _docstrings(tree)
        for node in ast.walk(tree):
            if (isinstance(node, ast.Constant) and isinstance(node.value, str) and node not in docs
                    and CLAIM.search(node.value) and (rel, node.value) not in NOT_PATIENT_FACING):
                offenders.append(f"{rel}:{node.lineno}: {node.value[:80]!r}")
    assert offenders == [], "derive the claim from care_team_notice:\n" + "\n".join(offenders)


def test_no_literal_template_key_names_a_notification_claim():
    claiming = _claiming_templates()
    offenders = []
    for rel, tree in _files():
        if rel in EXEMPT_FILES:
            continue
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            for keyword in node.keywords:
                value = keyword.value
                if (keyword.arg == "template_key" and isinstance(value, ast.Constant)
                        and isinstance(value.value, str)
                        and (value.value in claiming or value.value.startswith("care_team_notice_"))):
                    offenders.append(f"{rel}:{node.lineno}: template_key={value.value!r}")
    assert offenders == [], "\n".join(offenders)


def test_only_the_delivered_outcome_template_claims_a_notification():
    from app.services.care_team_notice import STATES, CareTeamNotice
    from app.services.notification_templates import TEMPLATES

    for state in STATES:
        entry = TEMPLATES[CareTeamNotice(state).template_key]
        assert set(entry["title"]) == set(entry["body"]) == {"en", "ru", "uz", "uz-Cyrl"}
        claims = any(CLAIM.search(text) for text in entry["body"].values())
        assert claims is (state == "delivered"), state
        assert not re.search(r"\b10[0-9]\b", " ".join(entry["body"].values())), "no emergency-call text"


# ── response keys that claim someone was alerted / notified ──────────────────
# `"doctor_alerted": alert_needed` (plans.py delay) answered true while nothing
# was sent. A response or schema field named *_alerted / *_notified states a
# delivery; the outcome is reported as `care_team_notice` (care_team_notice
# states) instead. The one remaining field below is written in the SAME
# transaction as the record it names, so it cannot claim what did not happen.
CLAIM_KEY = re.compile(r"(?:^|_)(?:alerted|notified)$")
CLAIM_KEY_SCANNED = ("app/api", "app/schemas", "app/services")
TRUE_BY_CONSTRUCTION = {
    # DoctorAction.notify_patient() is called only next to db.add(Message(...)) in
    # the same transaction (app/api/endpoints/actions.py); doctor-facing.
    ("app/schemas/actions.py", "patient_notified"),
    ("app/api/endpoints/actions.py", "patient_notified"),
}


def _claim_keys():
    for base in CLAIM_KEY_SCANNED:
        for path in sorted((ROOT / base).rglob("*.py")):
            rel = path.relative_to(ROOT).as_posix()
            tree = ast.parse(path.read_text(encoding="utf-8"))
            for node in ast.walk(tree):
                names = []
                if isinstance(node, ast.Dict):
                    names = [k.value for k in node.keys if isinstance(k, ast.Constant) and isinstance(k.value, str)]
                elif isinstance(node, ast.ClassDef):
                    names = [s.target.id for s in node.body
                             if isinstance(s, ast.AnnAssign) and isinstance(s.target, ast.Name)]
                elif isinstance(node, ast.Call):
                    names = [k.arg for k in node.keywords if k.arg]
                for name in names:
                    if CLAIM_KEY.search(name) and (rel, name) not in TRUE_BY_CONSTRUCTION:
                        yield f"{rel}:{node.lineno}: {name}"


def test_no_response_key_claims_an_alert_or_notification():
    offenders = sorted(set(_claim_keys()))
    assert offenders == [], "report the router outcome as care_team_notice:\n" + "\n".join(offenders)
