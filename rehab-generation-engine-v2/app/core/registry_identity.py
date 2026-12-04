"""Registry exercise identity: when a name is well posed enough to be offered.

RC-031, owner decision 2026-10-08 ("world class, no partial fix, no errors in
the future"):

* An exercise is identified by `exercise_id`, never by its name.
* Rows one specialty lists under the same name with DIFFERENT safety levels are
  an unresolved registry conflict: which row a generation reached would decide
  the safety envelope of the prescription. They are withheld from every
  generation read (fail closed) and disclosed, until clinicians resolve them.
* A registry write that would create such a conflict is refused. The only
  conflicts a write may leave in place are the groups already awaiting
  clinician review in the reviewed registry source, and no new row may join
  one (`data/registry-identity/awaiting-clinician-review.json`, which may only
  shrink).
* A same-name row of ANOTHER specialty is a different population's variant: it
  stays offerable, and the variants are disclosed beside it.

An unknown safety level is not "the same" as a known one: a group holding a
recorded level and a missing one conflicts (UNKNOWN never becomes SAFE).

This module decides identity only. It states no clinical value, changes no
registry row and adds no clinical rule.
"""

from __future__ import annotations

import json
from collections import defaultdict
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import Any, Iterable, Mapping

CONFLICT_CODE = "REGISTRY_IDENTITY_CONFLICT"
_PINNED = Path(__file__).resolve().parents[2] / "data" / "registry-identity" / "awaiting-clinician-review.json"


def name_key(name: Any) -> str:
    """The owned-name comparison key (formatting only; no word dropped)."""
    from app.features.plan_generation.application.registry_targeting import registry_name_key

    return registry_name_key(name) if isinstance(name, str) else ""


@dataclass(frozen=True)
class IdentityRow:
    exercise_id: str
    canonical_name: str
    specialty: str | None
    safety_level: str | None


@dataclass(frozen=True)
class ConflictGroup:
    name_key: str
    specialty: str | None
    #: (exercise_id, safety_level), sorted by id.
    members: tuple[tuple[str, str | None], ...]

    def as_dict(self) -> dict[str, Any]:
        return {
            "name_key": self.name_key,
            "specialty": self.specialty,
            "members": [{"exercise_id": i, "safety_level": s} for i, s in self.members],
        }


@dataclass(frozen=True)
class RegistryIdentityReport:
    withheld: tuple[ConflictGroup, ...] = ()
    #: name_key -> every offerable row carrying that name, (id, specialty, level).
    by_name: Mapping[str, tuple[tuple[str, str | None, str | None], ...]] = field(default_factory=dict)
    name_of: Mapping[str, str] = field(default_factory=dict)
    #: exercise_id -> the registry's own canonical name (for a finding's subject).
    canonical_name: Mapping[str, str] = field(default_factory=dict)

    @property
    def withheld_ids(self) -> frozenset[str]:
        return frozenset(i for g in self.withheld for i, _ in g.members)

    def variants_of(self, exercise_id: str) -> list[dict[str, Any]]:
        """Same-name rows of OTHER specialties whose safety level differs."""
        key = self.name_of.get(exercise_id)
        if not key:
            return []
        own = [r for r in self.by_name.get(key, ()) if r[0] == exercise_id]
        if not own:
            return []
        _, specialty, level = own[0]
        withheld = self.withheld_ids
        return [
            {"exercise_id": i, "specialty": s, "safety_level": l, "withheld": i in withheld}
            for i, s, l in self.by_name.get(key, ())
            if i != exercise_id and s != specialty and l != level
        ]


def identity_report(rows: Iterable[IdentityRow]) -> RegistryIdentityReport:
    """Conflicts among offerable rows (the caller passes only offerable rows)."""
    groups: dict[tuple[str, str | None], list[IdentityRow]] = defaultdict(list)
    by_name: dict[str, list[tuple[str, str | None, str | None]]] = defaultdict(list)
    name_of: dict[str, str] = {}
    canonical: dict[str, str] = {}
    for row in rows:
        key = name_key(row.canonical_name)
        if not key:
            continue
        groups[(key, row.specialty)].append(row)
        by_name[key].append((row.exercise_id, row.specialty, row.safety_level))
        name_of[row.exercise_id] = key
        canonical[row.exercise_id] = row.canonical_name
    withheld = tuple(
        ConflictGroup(
            name_key=key,
            specialty=specialty,
            members=tuple(sorted((r.exercise_id, r.safety_level) for r in members)),
        )
        for (key, specialty), members in sorted(groups.items(), key=lambda item: (item[0][0], str(item[0][1])))
        if len(members) > 1 and len({r.safety_level for r in members}) > 1
    )
    return RegistryIdentityReport(
        withheld=withheld,
        by_name={k: tuple(sorted(v)) for k, v in by_name.items()},
        name_of=name_of,
        canonical_name=canonical,
    )


def offerable_identity_rows(db: Any) -> list[IdentityRow]:
    """The narrow identity read of every offerable registry row (one SELECT)."""
    from app.models.exercise_library import ExerciseLibrary

    found = (
        db.query(
            ExerciseLibrary.exercise_id,
            ExerciseLibrary.canonical_name,
            ExerciseLibrary.specialty,
            ExerciseLibrary.safety_level,
        )
        .filter(*ExerciseLibrary.offerable())
        .all()
    )
    return [
        IdentityRow(
            str(row.exercise_id), getattr(row, "canonical_name", None) or "",
            getattr(row, "specialty", None), getattr(row, "safety_level", None),
        )
        for row in found
    ]


def registry_identity_report(db: Any) -> RegistryIdentityReport:
    return identity_report(offerable_identity_rows(db))


@lru_cache(maxsize=1)
def pinned_review_groups() -> dict[tuple[str, str], frozenset[str]]:
    """Groups awaiting clinician review in the reviewed registry source."""
    data = json.loads(_PINNED.read_text(encoding="utf-8"))
    return {
        (str(g["name_key"]), str(g["specialty"])): frozenset(str(i) for i in g["exercise_ids"])
        for g in data["groups"]
    }


def refused_groups(
    report: RegistryIdentityReport,
    touched: set[tuple[str, str | None]],
    pinned: Mapping[tuple[str, str], frozenset[str]] | None = None,
) -> list[ConflictGroup]:
    """The conflicts a write touching `touched` (name_key, specialty) would leave.

    A pinned group is tolerated only while every member is a pinned member.
    """
    pinned = pinned_review_groups() if pinned is None else pinned
    out = []
    for group in report.withheld:
        if (group.name_key, group.specialty) not in touched:
            continue
        allowed = pinned.get((group.name_key, group.specialty))
        if allowed is not None and {i for i, _ in group.members} <= allowed:
            continue
        out.append(group)
    return out


class RegistryIdentityConflictError(ValueError):
    """A registry write that would leave a same-specialty safety conflict."""

    code = CONFLICT_CODE

    def __init__(self, groups: list[ConflictGroup]):
        self.groups = [g.as_dict() for g in groups]
        super().__init__(
            f"{CONFLICT_CODE}: the write leaves exercises one specialty names alike with different "
            "safety levels; resolve the levels, rename or retire a row first: "
            + json.dumps(self.groups, sort_keys=True)
        )
