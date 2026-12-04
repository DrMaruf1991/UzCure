"""Plan metadata classification and the derived plan timeline.

Moved from candidate_pipeline.py unchanged; candidate_pipeline re-exports the names
other modules import from it.
"""

from __future__ import annotations

import json
import re

from typing import Any



_NON_CLINICAL_PLAN_FIELDS = frozenset(
    {"verdict", "decision", "output_language", "actions", "claim_provenance", "untranslated_terms"}
)


# Any source identifier an artifact can name: a PubMed id, a DOI, a policy
# reference or a registry id.
_IDENTIFIER = re.compile(
    r"(?:PMID:?\s*)?(\d{7,8})|(10\.\d{4,9}/[^\s\"\']+)|((?:policy|guideline):[a-z0-9:._-]+)|([A-Z][A-Z0-9]{2,}_[A-Z0-9_]{3,})",
    re.IGNORECASE,
)


_PATIENT_IDENTITY_METADATA = frozenset({"patient_name", "patient_id"})


# Calendar bookkeeping the scheduler reads. It STAYS a verified claim (complete
# clinical coverage: an authored field nobody adjudicated never proceeds, and
# zero is content), but the verifier is told what each field means, because
# `post_discharge_cap_weeks` (0 = no separate cap) went out with no semantics,
# came back INSUFFICIENT_INFORMATION ("field semantics undefined") and, being
# unrepairable, cancelled the one bounded repair for the three repairable
# findings beside it (production job bab41339, 2026-09-06). An
# INSUFFICIENT_INFORMATION verdict on one of these three paths is re-classed
# as a repairable UNSUPPORTED: the bounded repair can set a calendar value
# consistently with the plan, and the repaired leaf is re-verified.
_SCHEDULING_METADATA = frozenset({"start_date", "post_discharge_cap_weeks", "reward_day"})


# THE TIMELINE IS GROUNDED ONCE. `plan_metadata.total_duration_weeks` is the
# one clinical claim about the programme's length: the author cites the
# evidence for it once, the verifier judges it once. Everything else about
# the calendar is structure the server derives from it (`derive_timeline`)
# and never puts to the verifier: the total in days, a single phase's days,
# and the per-phase day counts a multi-phase author states as numbers.
# Measured on staging (61 author responses, 2026-09-29): four duration
# statements per plan restating one evidence fact were 8.5% of the author's
# output, and thirteen jobs were lost to "states no length" when one of the
# four was refused and pruned.
TIMELINE_CLAIM_PATH = "plan_metadata.total_duration_weeks"


_DERIVED_TIMELINE_PHASE_FIELDS = frozenset({"duration", "duration_days"})


_DERIVED_TIMELINE_METADATA_FIELDS = frozenset({"total_duration_days"})


TIMELINE_RULE_TOTAL_DAYS = "server:total-days-from-weeks"


TIMELINE_RULE_SINGLE_PHASE = "server:single-phase-days-from-total"


TIMELINE_RULE_PHASE_AUTHORED = "server:phase-days-as-authored"


TIMELINE_RULE_PHASE_PROSE = "server:phase-days-from-duration-span"


TIMELINE_RULE_TOTAL_FROM_PHASES = "server:total-from-phase-days"


def timeline_paths(plan: Any) -> list[str]:
    """Every timeline path of this plan: the one claim and its derived structure."""
    paths = [TIMELINE_CLAIM_PATH, "plan_metadata.total_duration_days"]
    for index, _ in enumerate((plan or {}).get("phases") or [] if isinstance(plan, dict) else []):
        paths.extend([f"phases.{index}.duration", f"phases.{index}.duration_days"])
    return paths


def timeline_inputs(plan: Any) -> str:
    """Every plan field `derive_timeline` reads or writes, canonically (HX F-G14).

    Equal values mean an equal derivation: the pipeline derives the timeline
    once, before verification, and derives it again only when these changed.
    """
    body = plan if isinstance(plan, dict) else {}
    metadata = body.get("plan_metadata") if isinstance(body.get("plan_metadata"), dict) else {}
    return json.dumps(
        {
            "shape": type(plan).__name__,
            "total_duration_weeks": metadata.get("total_duration_weeks"),
            "total_duration_days": metadata.get("total_duration_days"),
            "phases": [
                [phase.get("duration"), phase.get("duration_days")] if isinstance(phase, dict) else None
                for phase in (body.get("phases") or [])
            ],
        },
        sort_keys=True,
        ensure_ascii=False,
        default=str,
    )


def _positive_int(value: Any) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)) and 0 < int(value) <= 2_147_483_647:
        return int(value)
    return None


def derive_timeline(plan: Any) -> tuple[dict[str, Any], dict[str, Any]]:
    """The plan with its day counts derived from the grounded weeks, and the record.

    Deterministic, and applied to the plan before it is verified and again
    after the bounded repair, so the numbers the schedule reads always follow
    the one claim the verifier judged:

    - `plan_metadata.total_duration_days` = total_duration_weeks * 7;
    - a single phase's `duration_days` = that total (the phase IS the programme);
      an authored number that disagrees is kept in `record["authored"]` and
      reported as PHASE_SPLIT_DOES_NOT_MATCH_TOTAL, never dropped silently;
    - a multi-phase plan keeps each phase's authored `duration_days` (the
      prose span is only read when the number is missing; Uzbek spans such as
      "1–3-ҳафталар" do not parse, job 66dccc40), and the split is checked
      against the total: a mismatch is a problem the doctor settles, never a
      reason to prune;
    - a missing total is derived from the phases and reported as a problem.

    The record names the claim, every timeline path, the rule that produced
    each derived value, and the problems found. Nothing here is a clinical
    judgment; the clinical judgment is the verifier's verdict on the claim.
    """
    from app.services.prescription_time import exact_duration_days

    body = json.loads(json.dumps(plan or {}))
    record: dict[str, Any] = {
        "claim_path": TIMELINE_CLAIM_PATH,
        "paths": timeline_paths(body),
        "derived": {},
        "problems": [],
    }
    if not isinstance(body, dict):
        return body, record
    metadata = body.get("plan_metadata")
    if not isinstance(metadata, dict):
        metadata = {}
        body["plan_metadata"] = metadata
    phases = [phase for phase in (body.get("phases") or []) if isinstance(phase, dict)]
    weeks = _positive_int(metadata.get("total_duration_weeks"))

    phase_days: list[int | None] = []
    for index, phase in enumerate(phases):
        authored = _positive_int(phase.get("duration_days"))
        if authored is not None:
            phase_days.append(authored)
            record["derived"][f"phases.{index}.duration_days"] = TIMELINE_RULE_PHASE_AUTHORED
            continue
        parsed = exact_duration_days(str(phase.get("duration") or ""), ordinal_span=True)
        phase_days.append(parsed)
        if parsed is not None:
            phase["duration_days"] = parsed
            record["derived"][f"phases.{index}.duration_days"] = TIMELINE_RULE_PHASE_PROSE

    if weeks is None:
        if phases and all(days is not None for days in phase_days):
            total_days = sum(days for days in phase_days if days is not None)
            weeks = max(1, -(-total_days // 7))
            metadata["total_duration_weeks"] = weeks
            metadata["total_duration_days"] = total_days
            record["derived"][TIMELINE_CLAIM_PATH] = TIMELINE_RULE_TOTAL_FROM_PHASES
            record["derived"]["plan_metadata.total_duration_days"] = TIMELINE_RULE_TOTAL_FROM_PHASES
        record["problems"].append("TOTAL_NOT_AUTHORED")
    else:
        total_days = weeks * 7
        metadata["total_duration_days"] = total_days
        record["derived"]["plan_metadata.total_duration_days"] = TIMELINE_RULE_TOTAL_DAYS
        if len(phases) == 1:
            # The single phase IS the programme, so the schedule reads the
            # verified total. An authored number that disagrees is not
            # overwritten silently (ledger OM-78): it is kept in the record and
            # the disagreement is a problem the doctor settles.
            if phase_days[0] is not None and phase_days[0] != total_days:
                record["authored"] = {"phases.0.duration_days": phase_days[0]}
                record["problems"].append("PHASE_SPLIT_DOES_NOT_MATCH_TOTAL")
            phases[0]["duration_days"] = total_days
            phase_days = [total_days]
            record["derived"]["phases.0.duration_days"] = TIMELINE_RULE_SINGLE_PHASE
        elif phases and all(days is not None for days in phase_days):
            if sum(days for days in phase_days if days is not None) != total_days:
                record["problems"].append("PHASE_SPLIT_DOES_NOT_MATCH_TOTAL")
    if any(days is None for days in phase_days):
        record["problems"].append("PHASE_LENGTH_UNREADABLE")
    return body, record
