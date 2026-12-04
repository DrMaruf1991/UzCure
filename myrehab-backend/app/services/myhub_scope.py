"""One specialty scope for every MyHub section (ADD-SPEC-002/003).

MyHub content — News (journal feed), Board Exams, Clinical Cases, Congress/CME
(events, fellowships, digest) and the EB evidence feed — is visible to a doctor
only when its specialty tag resolves into the doctor's CURRENT verified
specialty or declared subspecialties. The scope is computed from the Doctor
profile on every request, so a specialty change is reflected on the next read.

Before this module each section decided on its own: two filtered by doctor id
only, two had no filter, two compared raw strings (an LLM's "Neurosurgery"
never matched the stored key "neurosurgery"), and the EB feed ignored
subspecialties.

Rules:
- The doctor must have a real specialty with specialty_status "verified";
  otherwise every MyHub read answers 409 ``verified_specialty_required`` —
  the same answer GET /api/eb-feed/feed already gave. Never an all-fields feed.
- A content tag matches when its cleaned spelling or its resolved vocabulary
  key (``parent_specialty``) is one of the doctor's scope terms. Placeholder
  tags ("general", "unspecified", blank, NULL) match nobody.
- Scope terms: the specialty key, each subspecialty's cleaned spelling and its
  resolved key. Subspecialties are validated against the specialty at write
  time (``validate_subspecialties``), so this never widens to unrelated fields.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Callable, Iterable, Iterator, TypeVar

from fastapi import HTTPException
from sqlalchemy.orm import Query, Session

from app.models.doctor import Doctor
from app.services.doctor_specialty import public_specialty
from app.services.specialty_domains import _clean_key, parent_specialty

VERIFIED_SPECIALTY_REQUIRED = "verified_specialty_required"

T = TypeVar("T")


@dataclass(frozen=True)
class SpecialtyScope:
    doctor: Doctor
    terms: frozenset[str]

    def matches(self, tags: object) -> bool:
        return bool(content_terms(tags) & self.terms)


def _terms_of(value: object) -> set[str]:
    if not isinstance(value, str):
        return set()
    if public_specialty(value) is None:
        return set()
    clean = _clean_key(value)
    terms = {clean} if clean else set()
    parent = parent_specialty(value)
    if parent:
        terms.add(parent)
    return terms


def content_terms(tags: object) -> frozenset[str]:
    """Every term a content item's specialty tag (a string or a list of them) resolves to."""
    if isinstance(tags, str):
        tags = [tags]
    if not isinstance(tags, (list, tuple, set, frozenset)):
        return frozenset()
    found: set[str] = set()
    for tag in tags:
        found |= _terms_of(tag)
    return frozenset(found)


def specialty_scope(doctor: Doctor | None) -> SpecialtyScope | None:
    """The doctor's MyHub scope, or None when no specialty is confirmed."""
    if doctor is None or getattr(doctor, "specialty_status", None) != "verified":
        return None
    if public_specialty(getattr(doctor, "specialty", None)) is None:
        return None
    terms = set(_terms_of(doctor.specialty))
    for sub in getattr(doctor, "subspecialties", None) or []:
        terms |= _terms_of(sub)
    if not terms:
        return None
    return SpecialtyScope(doctor=doctor, terms=frozenset(terms))


def require_specialty_scope(db: Session, user_id: int) -> SpecialtyScope:
    """404 without a Doctor profile; 409 verified_specialty_required without a confirmed specialty."""
    doctor = db.query(Doctor).filter(Doctor.user_id == int(user_id)).first()
    if doctor is None:
        raise HTTPException(status_code=404, detail="Doctor profile not found")
    scope = specialty_scope(doctor)
    if scope is None:
        raise HTTPException(status_code=409, detail=VERIFIED_SPECIALTY_REQUIRED)
    return scope


def iter_in_scope(
    query: Query, tags_of: Callable[[T], object], scope: SpecialtyScope, batch: int = 200
) -> Iterator[T]:
    """Walk an ordered query in pages, yielding only rows in scope.

    Filtering after a fixed ``limit * 5`` window starved a specialty whenever
    newer rows of other fields filled the window; paging reads until the caller
    stops.
    """
    offset = 0
    while True:
        page = query.offset(offset).limit(batch).all()
        for row in page:
            if scope.matches(tags_of(row)):
                yield row
        if len(page) < batch:
            return
        offset += batch


def first_in_scope(
    query: Query, tags_of: Callable[[T], object], scope: SpecialtyScope, limit: int
) -> list[T]:
    rows: list[T] = []
    if limit <= 0:
        return rows
    for row in iter_in_scope(query, tags_of, scope):
        rows.append(row)
        if len(rows) >= limit:
            break
    return rows


def canonical_content_specialty(value: str | None, fallback: str | None = None) -> str | None:
    """The stored specialty tag for generated content: the vocabulary key when one resolves."""
    for candidate in (value, fallback):
        key = parent_specialty(candidate) if public_specialty(candidate) else ""
        if key:
            return key
    return None


def normalise_specialty_tags(raw: Iterable[object] | None) -> list[str]:
    """Clean a submitted specialty list, keeping the submitter's words AND the resolved key.

    "paediatric interventional cardiology" is stored with "cardiology", so the item is
    findable at either level; placeholders are dropped. Order kept, duplicates removed.
    """
    out: dict[str, None] = {}
    for item in raw or []:
        if not isinstance(item, str) or public_specialty(item) is None:
            continue
        value = " ".join(item.split()).strip().lower()
        if not value:
            continue
        out.setdefault(value, None)
        parent = parent_specialty(value)
        if parent:
            out.setdefault(parent, None)
    return list(out)
