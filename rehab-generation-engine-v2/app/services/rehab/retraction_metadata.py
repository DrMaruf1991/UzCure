"""NLM publication metadata, not clinical vocabulary or title matching.

Source: https://www.nlm.nih.gov/bsd/policy/errata.html
The older Retraction of Publication label appears in previously cached records.
"""
from collections.abc import Iterable


RETRACTION_PUBLICATION_TYPES = frozenset({
    "retracted publication", "retraction notice", "retraction of publication",
})


def is_retraction(publication_types: Iterable[str] | None) -> bool:
    return any(str(value).strip().casefold() in RETRACTION_PUBLICATION_TYPES
               for value in publication_types or ())
