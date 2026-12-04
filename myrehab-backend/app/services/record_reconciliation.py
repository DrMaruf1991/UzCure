"""Merging two hospitals' records without deciding which one is right (v7 18/76).

    "Never silently overwrite one hospital's clinical fact with another
     hospital's conflicting fact."                                      — §18

    "conflicting medication, allergy, diagnosis, lab or plan facts remain
     SEPARATELY REPRESENTED until reconciled"                           — §76

    "'LATEST TIMESTAMP WINS' IS NOT A UNIVERSAL CLINICAL TRUTH RULE; recency is
     one reconciliation input"                                          — §76

THE RULE THIS MODULE EXISTS TO BREAK

Every merge algorithm reaches for last-write-wins, because it always produces an
answer and the answer is usually right. In a clinical record it is the wrong
default, and the failure is silent:

    Hospital A, six months ago:  warfarin 5mg daily
    Hospital B, yesterday:       warfarin 10mg daily

Last-write-wins says 10mg. But B may have recorded a historical dose from a
patient interview, or transcribed it wrong, or be describing a different
episode. The single fact that B's row is newer says nothing about which dose the
patient should take tonight, and a system that answers 10mg has not reconciled
anything — it has hidden a disagreement behind a timestamp.

So `reconcile` never picks. Facts that are genuinely equivalent collapse into
one entry carrying all its sources. Facts that differ stay separate, marked
conflicting, with every source visible, until a clinician resolves them.

Recency is still reported — `most_recent_source` is on every group — because v7
calls it "one reconciliation input". It is offered to the person deciding, and
never used to decide.

WHAT COUNTS AS EQUIVALENT

    "deterministic deduplication is permitted ONLY when equivalence is
     established under governed rules"                                  — §76

Two facts are equivalent when they carry the same code from the same code
system AND the same clinically significant value. Same code with different
values is the conflict case, not the dedup case. Facts with no code are never
deduplicated: "Aspirin" and "aspirin 75mg" may or may not be the same thing, and
guessing is how a dose disappears.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

logger = logging.getLogger(__name__)

STATUS_AGREED = "agreed"
STATUS_SINGLE_SOURCE = "single_source"
STATUS_CONFLICT = "conflict"


@dataclass(frozen=True)
class SourceFact:
    """One clinical fact as one organisation recorded it.

    `recorded_at` is kept for display and for the recency hint, never as a
    tie-breaker. `source_organization` is mandatory: a fact whose origin is
    unknown cannot be reconciled against anything, because a reviewer cannot
    weigh it.
    """

    category: str
    source_organization: str
    value: Any
    recorded_at: datetime | None = None
    code: str | None = None
    code_system: str | None = None
    display: str | None = None
    source_actor: str | None = None
    provenance: dict = field(default_factory=dict)


def _aware(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    return value if value.tzinfo is not None else value.replace(tzinfo=timezone.utc)


def _identity(fact: SourceFact) -> tuple:
    """What makes two facts describe the same clinical subject.

    Coded facts group by (system, code): two hospitals naming the same drug are
    talking about the same thing whether they agree on the dose or not, and
    grouping them is what surfaces the disagreement.

    Uncoded facts group by their own identity -- `id(fact)` -- so they never
    merge with anything. That is deliberate: without a code there is no
    governed rule establishing equivalence, and §76 permits deterministic
    deduplication only where such a rule exists.
    """
    if fact.code and fact.code_system:
        return (fact.category, fact.code_system, fact.code)
    return (fact.category, "__uncoded__", id(fact))


def _comparable(value: Any) -> Any:
    """Normalise a value just enough to recognise it as itself.

    Whitespace and case are presentation; they are not clinical differences.
    Nothing beyond that is normalised, because deciding that "5mg" and "5 mg
    daily" are the same claim is exactly the judgement this module refuses to
    make on its own.
    """
    if isinstance(value, str):
        return " ".join(value.split()).casefold()
    return value


def reconcile(facts: list[SourceFact]) -> list[dict]:
    """Group facts by clinical subject, preserving every disagreement.

    Returns one entry per subject. An entry is `agreed` when its sources say the
    same thing, `conflict` when they do not, and `single_source` when only one
    organisation reported it. Conflicts keep every version.
    """
    groups: dict[tuple, list[SourceFact]] = {}
    for fact in facts:
        groups.setdefault(_identity(fact), []).append(fact)

    out: list[dict] = []
    for key, members in groups.items():
        distinct: list[SourceFact] = []
        for m in members:
            if not any(_comparable(m.value) == _comparable(d.value) for d in distinct):
                distinct.append(m)

        organizations = sorted({m.source_organization for m in members})

        if len(distinct) > 1:
            status = STATUS_CONFLICT
        elif len(organizations) > 1:
            # Several organisations, one value: genuine corroboration.
            status = STATUS_AGREED
        else:
            status = STATUS_SINGLE_SOURCE

        entry = {
            "category": members[0].category,
            "code": members[0].code,
            "code_system": members[0].code_system,
            "display": members[0].display,
            "status": status,
            # Surfaced at the top so a renderer cannot show a conflicted fact as
            # though it were settled.
            "is_conflict": status == STATUS_CONFLICT,
            "source_organizations": organizations,
            "values": [
                {
                    "value": m.value,
                    "source_organization": m.source_organization,
                    "source_actor": m.source_actor,
                    "recorded_at": _aware(m.recorded_at).isoformat() if m.recorded_at else None,
                    "provenance": dict(m.provenance),
                }
                for m in distinct
            ],
            # Recency as an INPUT, never an outcome. v7 is explicit that latest
            # timestamp is not a clinical truth rule, so this names the most
            # recent source without promoting its value.
            "most_recent_source": _most_recent(distinct),
            "resolved_value": None,
        }

        if status == STATUS_CONFLICT:
            logger.info(
                "record_conflict_preserved category=%s code=%s sources=%s",
                entry["category"],
                entry["code"],
                ",".join(organizations),
            )
        else:
            # Not a decision: with one distinct value there is nothing to decide.
            entry["resolved_value"] = distinct[0].value

        out.append(entry)

    out.sort(key=lambda e: (not e["is_conflict"], e["category"], str(e["code"] or "")))
    return out


def _most_recent(distinct: list[SourceFact]) -> dict | None:
    dated = [m for m in distinct if m.recorded_at is not None]
    if not dated:
        return None
    newest = max(dated, key=lambda m: _aware(m.recorded_at))
    return {
        "source_organization": newest.source_organization,
        "recorded_at": _aware(newest.recorded_at).isoformat(),
        # Spelled out so nobody reads this block as the answer.
        "note": "recency is one input to reconciliation, not the resolution",
    }


def unresolved_conflicts(reconciled: list[dict]) -> list[dict]:
    """The entries a clinician still has to decide.

    This is what a Patient 360 must surface rather than smooth over, and what
    §18 means by "retaining source provenance and conflict visibility".
    """
    return [e for e in reconciled if e["is_conflict"]]


def safety_critical_conflicts(reconciled: list[dict]) -> list[dict]:
    """Conflicts that can hurt someone before anyone gets round to them.

    A disagreement about a past procedure can wait for the next review. A
    disagreement about an allergy or a current medication cannot: acting on
    either version while the other is true is how a patient is harmed by a
    record that looked complete.
    """
    critical = {"allergies", "medications"}
    return [e for e in reconciled if e["is_conflict"] and e["category"] in critical]
