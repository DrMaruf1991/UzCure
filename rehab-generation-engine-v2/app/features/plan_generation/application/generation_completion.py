"""Completion evidence for the four-language draft, separate from job persistence.

``succeeded`` preserves the doctor's paid-for draft and its review/edit routes.
It cannot attest that unavailable or stale presentations were generated. Every
reader uses current master authority; original-generation timing uses only the
immutable generated artifact, never a later edit or presentation refresh.
"""
from typing import Any

from .plan_presentations import LANGUAGES, materialize_presentation
from .presentation_authority import active_contract

CONTRACT_VERSION = "generation-completion/1.0.0"
INCOMPLETE_STEP = "presentations_incomplete"
NO_PLAN_REASON = "no_plan_generated"
_UNAVAILABLE = {"MISSING", "UNVERIFIED", "BUDGET_EXHAUSTED", "STALE"}


def _observe(contract: tuple[dict, dict] | None) -> dict[str, Any]:
    if contract is None:
        return {
            "state": "unavailable", "master_revision": None,
            "ready_languages": [], "locale_states": {},
            "reasons": ["four_language_contract_unavailable"], "held_sentences": {},
        }
    master, views = contract
    rows = views.get("presentations") or {}
    states, reasons, ready = {}, [], []
    held: dict[str, int] = {}
    for language in LANGUAGES:
        row = rows.get(language) if isinstance(rows, dict) else None
        row = row if isinstance(row, dict) else {}
        state = row.get("state", "MISSING")
        state = state if isinstance(state, str) else "INVALID"
        try:
            if views.get("master_revision") != master.get("revision"):
                raise ValueError("stale presentation set")
            materialize_presentation(master, row, expected_language=language)
        except (ValueError, KeyError, TypeError, IndexError):
            state = state if state in _UNAVAILABLE else "INVALID"
            reason = row.get("reason") if state != "INVALID" else None
            reasons.append(f"{language}:{reason or state.lower()}")
        else:
            state = "READY"
            ready.append(language)
            # Decision 2 (2026-10-16): a delivered language may hold sentences the
            # verifier did not confirm; they are counted here and the draft is
            # never "complete" while one is held.
            count = len(row.get("held_paths") or {}) if isinstance(row.get("held_paths"), dict) else 0
            # The doctor-facing review's held texts count the same way (one rule, one owner).
            review_row = ((views.get("review") or {}).get("languages") or {}).get(language) or {}
            if isinstance(review_row, dict) and review_row.get("state") == "READY" \
                    and isinstance(review_row.get("held_paths"), dict):
                count += len(review_row["held_paths"])
            if count:
                held[language] = count
                reasons.append(f"{language}:text_held:{count}")
        states[language] = state
    return {
        "state": "complete" if len(ready) == len(LANGUAGES) and not held else "incomplete",
        "master_revision": master.get("revision"),
        "ready_languages": ready, "locale_states": states, "reasons": reasons,
        "held_sentences": held,
    }


def generation_completion(result: dict | None) -> dict[str, Any]:
    result = result if isinstance(result, dict) else {}
    current = _observe(active_contract(result))
    artifact = (result.get("__meta") or {}).get("artifact") or {}
    initial = _observe(active_contract({"__meta": {"artifact": artifact}}))
    # A doctor draft is not a generated plan, whatever its locales say: its
    # four READY rows are the server's typed notice (plan_presentations.
    # typed_presentations), and a remainder draft is incomplete by definition.
    # Counting it complete made a technical stop a machine-generation success
    # in the timing/SLO (independent audit IA-02, 2026-10-09).
    from .doctor_draft import is_doctor_draft

    drafted = is_doctor_draft(artifact)
    if not _has_plan(result) and current["state"] != "unavailable":
        # NO PLAN, NO PRESENTATIONS (staging job bbc6df55, 2026-10-10). An empty
        # draft body (no phases) carried four READY typed-notice rows, so the
        # contract certified four languages and an available draft for a run
        # that generated nothing. A locale is READY only for a plan; once the
        # doctor's edit gives the draft phases, the ordinary evidence applies.
        current = {
            "state": "incomplete",
            "master_revision": current.get("master_revision"),
            "ready_languages": [],
            "locale_states": {language: "MISSING" for language in LANGUAGES},
            "reasons": [f"{language}:{NO_PLAN_REASON}" for language in LANGUAGES],
            "held_sentences": {},
        }
    return {
        "contract_version": CONTRACT_VERSION,
        "draft_available": bool(result) and _has_plan(result),
        "plan_available": _has_plan(result),
        "required_languages": list(LANGUAGES),
        **current,
        "initial_generation_complete": (
            False if drafted
            else initial["state"] == "complete" if initial["state"] != "unavailable" else None
        ),
    }


def has_plan(result: Any) -> bool:
    """Whether a result holds a plan: the one rule every language-readiness reader uses."""
    phases = result.get("phases") if isinstance(result, dict) else None
    return isinstance(phases, list) and any(isinstance(phase, dict) and phase for phase in phases)


_has_plan = has_plan


def completion_progress_step(step: str | None, status: str, completion: dict) -> str:
    # Historical jobs also cross this boundary on read. Refresh may have made
    # a once-incomplete master ready; only its current evidence restores done.
    if status in {"succeeded", "approving", "approved", "rejected"}:
        if completion.get("plan_available") is False:
            # No plan: there are no presentations to be incomplete. The run's
            # stop is stated by the typed outcome, not by a presentation step.
            return step or ""
        if completion["state"] == "incomplete":
            return INCOMPLETE_STEP
        if completion["state"] == "complete":
            return "done"
    return step or ""


def record_generation_completion(result: dict) -> dict[str, Any]:
    """Stamp current server-derived evidence without changing legacy plan bodies."""
    completion = generation_completion(result)
    if completion["state"] != "unavailable":
        result.setdefault("__meta", {})["generation_completion"] = completion
    return completion
