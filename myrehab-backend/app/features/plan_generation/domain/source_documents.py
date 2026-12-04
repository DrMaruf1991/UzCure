"""Canonical identity set for current and legacy attachment contracts."""

from collections.abc import Iterable


def attached_document_ids(
    document_id: int | None = None, document_ids: Iterable[int] | None = None
) -> list[int]:
    values = list(document_ids or ())
    if document_id is not None:
        values.append(document_id)
    if any(type(value) is not int or value <= 0 for value in values):
        raise ValueError("Every attached document ID must be a positive integer.")
    return sorted(set(values))
