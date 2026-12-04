"""One rule for an evidence passage longer than its bound (SILENT-4).

A passage cut to its bound WITHOUT saying so reads as the source's whole text:
the author and the verifier then treat what the cut removed as something the
source does not say (an interaction listed after the cut of a label's
interaction section; a result reported after the cut of an abstract). Every
bounded passage therefore ends with a marker that states the cut and its size.
"""

from __future__ import annotations


def bounded_passage(text: str, limit: int, *, unit: str) -> tuple[str, bool]:
    """(passage within `limit` characters plus a stated cut marker, whether it was cut)."""
    if len(text) <= limit:
        return text, False
    return (
        text[:limit]
        + f" [... {unit} shortened: the first {limit} of {len(text)} characters are shown; "
        "the rest is in the cited source and was not read here.]"
    ), True
