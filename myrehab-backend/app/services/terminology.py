"""Terminology operations — v7 section 26B.

Every operation the specification names, in one place, so codes stop being
validated ad hoc (or not at all) at a dozen call sites:

    validate_code       is this code real, and may it still be used?
    lookup              what does it mean, and how is it written in this language?
    expand              what is in this value set?
    translate           what is the governed mapping to another system?
    deprecated_in_use   which stored codes have since been withdrawn?

TWO RULES THAT ARE NOT NEGOTIABLE HERE

1. An unknown code is UNKNOWN, never "probably fine".
   validate_code distinguishes unknown / deprecated / retired / active. A caller
   that cannot tell those apart will treat a withdrawn code as current, which is
   how a diagnosis silently changes meaning across a revision boundary.

2. A translation without an equivalence is not a translation.
   translate always returns the equivalence, and `unmatched` is a real answer.
   Returning a target code with no statement of how close it is invites callers
   to treat "roughly similar" as "the same clinical fact".

Language affects DISPLAY only. `lookup(..., language="ru")` returns the Russian
designation of the SAME concept; it can never return a different code. That is
v7's "multilingual display terms without changing underlying coded meaning".
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import date

from sqlalchemy.orm import Session

from app.models.terminology import (
    CONCEPT_ACTIVE,
    CONCEPT_DEPRECATED,
    CONCEPT_RETIRED,
    EQUIV_UNMATCHED,
    TerminologyConcept,
    TerminologyConceptMap,
    TerminologyDesignation,
    TerminologySystem,
    TerminologyValueSet,
    TerminologyValueSetMember,
)

logger = logging.getLogger(__name__)


class TerminologyError(ValueError):
    """A malformed terminology request — not a lookup miss."""


@dataclass(frozen=True)
class ValidationResult:
    """Why a code is or is not usable, stated precisely enough to act on."""

    valid: bool  # the code exists in the system at all
    usable: bool  # ...and may be used for NEW coding
    status: str | None  # active | deprecated | retired | None when unknown
    display: str | None
    system_version: str | None
    replaced_by_code: str | None
    message: str

    def to_dict(self) -> dict:
        return {
            "valid": self.valid,
            "usable": self.usable,
            "status": self.status,
            "display": self.display,
            "system_version": self.system_version,
            "replaced_by_code": self.replaced_by_code,
            "message": self.message,
        }


def _resolve_system(db: Session, uri: str, version: str | None = None) -> TerminologySystem | None:
    q = db.query(TerminologySystem).filter(TerminologySystem.uri == uri)
    if version:
        q = q.filter(TerminologySystem.version == version)
    else:
        q = q.filter(TerminologySystem.is_active.is_(True))
    return q.order_by(TerminologySystem.id.desc()).first()


def validate_code(
    db: Session, *, system_uri: str, code: str, version: str | None = None
) -> ValidationResult:
    """Is this code real, and may it still be used for new records?

    `valid` and `usable` are separate on purpose. A deprecated code is valid —
    historical records containing it must keep resolving — but is not usable for
    new coding. Collapsing the two would either break history or let withdrawn
    codes keep spreading.
    """
    if not system_uri or not code:
        raise TerminologyError("system_uri and code are both required")

    system = _resolve_system(db, system_uri, version)
    if system is None:
        return ValidationResult(
            valid=False,
            usable=False,
            status=None,
            display=None,
            system_version=None,
            replaced_by_code=None,
            message=f"code system {system_uri!r} is not registered",
        )
    if system.content_is_licensed:
        # Being honest about not knowing is the correct answer. Claiming a code
        # is valid because the vocabulary is absent would be the dangerous one.
        concept = (
            db.query(TerminologyConcept)
            .filter(TerminologyConcept.system_id == system.id, TerminologyConcept.code == code)
            .first()
        )
        if concept is None:
            return ValidationResult(
                valid=False,
                usable=False,
                status=None,
                display=None,
                system_version=system.version,
                replaced_by_code=None,
                message=(
                    f"{system.name} content is licensed and not loaded; this code cannot be "
                    f"verified here. It is not asserted valid."
                ),
            )

    concept = (
        db.query(TerminologyConcept)
        .filter(TerminologyConcept.system_id == system.id, TerminologyConcept.code == code)
        .first()
    )
    if concept is None:
        return ValidationResult(
            valid=False,
            usable=False,
            status=None,
            display=None,
            system_version=system.version,
            replaced_by_code=None,
            message=f"code {code!r} is not present in {system.name} {system.version}",
        )

    usable = concept.status == CONCEPT_ACTIVE
    if concept.status == CONCEPT_DEPRECATED:
        message = f"code {code!r} is deprecated; resolve it but do not use it for new records"
    elif concept.status == CONCEPT_RETIRED:
        message = f"code {code!r} was retired on {concept.retired_date}"
    else:
        message = "active"
    return ValidationResult(
        valid=True,
        usable=usable,
        status=concept.status,
        display=concept.display,
        system_version=system.version,
        replaced_by_code=concept.replaced_by_code,
        message=message,
    )


def lookup(
    db: Session,
    *,
    system_uri: str,
    code: str,
    language: str | None = None,
    version: str | None = None,
) -> dict | None:
    """The concept, displayed in `language` where a designation exists.

    Falls back to the canonical display rather than returning nothing: a
    clinician reading an unfamiliar language is better served by the canonical
    term than by a blank.
    """
    system = _resolve_system(db, system_uri, version)
    if system is None:
        return None
    concept = (
        db.query(TerminologyConcept)
        .filter(TerminologyConcept.system_id == system.id, TerminologyConcept.code == code)
        .first()
    )
    if concept is None:
        return None

    display = concept.display
    designation_language = None
    if language:
        row = (
            db.query(TerminologyDesignation)
            .filter(
                TerminologyDesignation.concept_id == concept.id,
                TerminologyDesignation.language == language,
            )
            .order_by(TerminologyDesignation.use.asc())
            .first()
        )
        if row is not None:
            display = row.display
            designation_language = row.language

    return {
        "system": system.uri,
        "system_version": system.version,
        "code": concept.code,
        # The canonical meaning, always present and never language-dependent.
        "display": concept.display,
        # What to SHOW. Same concept, possibly a different language.
        "display_localized": display,
        "display_language": designation_language,
        "status": concept.status,
        "replaced_by_code": concept.replaced_by_code,
        "effective_date": concept.effective_date.isoformat() if concept.effective_date else None,
    }


def expand(db: Session, *, value_set_uri: str, version: str | None = None) -> dict | None:
    """The concepts a value set contains, with withdrawn ones marked."""
    q = db.query(TerminologyValueSet).filter(TerminologyValueSet.uri == value_set_uri)
    if version:
        q = q.filter(TerminologyValueSet.version == version)
    vs = q.order_by(TerminologyValueSet.id.desc()).first()
    if vs is None:
        return None

    rows = (
        db.query(TerminologyConcept, TerminologySystem)
        .join(
            TerminologyValueSetMember,
            TerminologyValueSetMember.concept_id == TerminologyConcept.id,
        )
        .join(TerminologySystem, TerminologySystem.id == TerminologyConcept.system_id)
        .filter(TerminologyValueSetMember.value_set_id == vs.id)
        .all()
    )
    return {
        "value_set": vs.uri,
        "version": vs.version,
        "name": vs.name,
        "total": len(rows),
        "concepts": [
            {
                "system": system.uri,
                "code": concept.code,
                "display": concept.display,
                "status": concept.status,
            }
            for concept, system in rows
        ],
    }


def translate(db: Session, *, source_uri: str, code: str, target_uri: str) -> dict:
    """Governed mapping between systems. Always states how close the match is.

    An absent mapping returns `matched: False` rather than a guess. v7 forbids
    free-text matching where a governed binding is expected, and a silent
    approximation is exactly that failure wearing a coded costume.
    """
    source = _resolve_system(db, source_uri)
    target = _resolve_system(db, target_uri)
    if source is None or target is None:
        return {
            "matched": False,
            "source": source_uri,
            "target": target_uri,
            "code": code,
            "matches": [],
            "message": "one or both code systems are not registered",
        }

    today = date.today()
    rows = (
        db.query(TerminologyConceptMap)
        .filter(
            TerminologyConceptMap.source_system_id == source.id,
            TerminologyConceptMap.source_code == code,
            TerminologyConceptMap.target_system_id == target.id,
        )
        .all()
    )
    live = [r for r in rows if r.retired_date is None or r.retired_date > today]

    matches = [
        {
            "code": r.target_code,
            "equivalence": r.equivalence,
            "asserted_by": r.asserted_by,
            "comment": r.comment,
        }
        for r in live
        if r.equivalence != EQUIV_UNMATCHED
    ]
    unmatched = [r for r in live if r.equivalence == EQUIV_UNMATCHED]

    if matches:
        message = "mapped"
    elif unmatched:
        # Someone looked and recorded that no safe mapping exists. That is a
        # stronger answer than silence.
        message = "explicitly recorded as having no safe mapping"
    else:
        message = "no governed mapping exists; do not infer one"

    return {
        "matched": bool(matches),
        "source": source.uri,
        "source_version": source.version,
        "target": target.uri,
        "target_version": target.version,
        "code": code,
        "matches": matches,
        "message": message,
    }


def deprecated_in_use(db: Session, *, system_uri: str, codes: list[str]) -> list[dict]:
    """Which of these stored codes have since been withdrawn.

    The detection v7 asks for. Feed it the codes a table actually holds and it
    reports the ones that are no longer safe to keep using.
    """
    system = _resolve_system(db, system_uri)
    if system is None or not codes:
        return []
    rows = (
        db.query(TerminologyConcept)
        .filter(
            TerminologyConcept.system_id == system.id,
            TerminologyConcept.code.in_(codes),
            TerminologyConcept.status != CONCEPT_ACTIVE,
        )
        .all()
    )
    return [
        {
            "code": r.code,
            "status": r.status,
            "display": r.display,
            "replaced_by_code": r.replaced_by_code,
            "retired_date": r.retired_date.isoformat() if r.retired_date else None,
        }
        for r in rows
    ]
