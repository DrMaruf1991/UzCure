"""Collapse catalogue rows that are the same item recorded twice.

MyHub showed "ESC Congress 2026" twice under Congress & CME, and the same
guideline twice under News. Measured on production: cme_events holds 3 rows and
two of them are the same congress (ids 1 and 2, identical name and start_date),
and doctor_journal_feeds holds 70 rows for doctor 1 with two titles appearing
twice (ids 33/56 and 36/59).

They are distinct rows with distinct primary keys, so nothing keyed on `id` can
tell them apart — which is why the UI, which keys its list by `id`, rendered
both. The natural identity key is not populated either: none of the duplicated
journal rows carry a source_pmid, so a uniqueness constraint on that column
would not have caught them.

Identity here is therefore the content a reader would use to decide two entries
are the same thing: a congress is its name on its start date, an article is its
title in a doctor's feed. That is a display-layer rule, deliberately: it repairs
what readers see without deleting rows that other records may reference, and it
keeps working for duplicates already in the database as well as any the
ingestion path creates later.
"""

from __future__ import annotations

from typing import Callable, Iterable, List, TypeVar

T = TypeVar("T")


def dedupe_by(items: Iterable[T], identity: Callable[[T], object]) -> List[T]:
    """Keep the first row for each identity, preserving the caller's order.

    Order matters: callers sort before calling (soonest congress first, newest
    article first), so "first" is the one the reader should see. A row whose
    identity is None or empty is passed through untouched rather than collapsed
    with every other incomplete row.
    """
    seen: set = set()
    out: List[T] = []
    for item in items:
        key = identity(item)
        if key is None or key == "" or key in ("", None):
            out.append(item)
            continue
        if key in seen:
            continue
        seen.add(key)
        out.append(item)
    return out


def _norm(value: object) -> str:
    return str(value).strip().casefold() if value is not None else ""


def event_identity(event) -> object:
    """A congress is its name on its start date.

    Not name alone: an annual congress legitimately recurs, and collapsing 2026
    into 2025 would hide a real event rather than a duplicate.
    """
    name = _norm(getattr(event, "name", None))
    if not name:
        return None
    return (name, getattr(event, "start_date", None))


def journal_identity(item) -> object:
    """An article is its title, falling back to its identifier.

    The first version of this put PMID first, on the reasoning that an
    identifier is a truer identity than a string. Measured against production,
    that was the wrong rule for this job: the two rows the doctor sees twice —
    "2025 ACC/AHA/ACEP/NAEMSP/SCAI Guideline for the Management of Acute
    Coronary Syndromes", ids 36 and 59 — carry PMIDs 40014670 and 40013746. They
    are not a data-integrity fault; a guideline co-published in two journals is
    indexed twice, and both records are real.

    But this is a display rule, and the card renders the title, the bottom line
    and the specialty — never the journal — so two such rows are indistinguishable
    to the reader. Collapsing on what is shown is what removes the duplicate the
    reader actually experiences. Identifier stays as the fallback for a row with
    no title, where it is the only identity available.
    """
    title = _norm(getattr(item, "title", None))
    if title:
        return ("title", title)
    pmid = _norm(getattr(item, "source_pmid", None))
    if pmid:
        return ("pmid", pmid)
    doi = _norm(getattr(item, "source_doi", None))
    return ("doi", doi) if doi else None
