"""Per-entry storage of a generation checkpoint (DB-2; ledger/decisions.md DB-2, W6-f, OM-23/24, F-07,
L-35, HX L-34).

Document shape is unchanged: {"identity": {...}, "entries": {key: record}} (plus header keys such as
the carry-forward marker). Storage changed: `plan_generation_jobs.candidate_checkpoint_json` holds the
header with an empty `entries`, and every entry is one row of `plan_generation_checkpoint_entries`
with its own encrypted value and a plaintext structural `state`. A document stored before v1155 keeps
its entries inside the header; every reader merges the two (a row wins over a header entry of the
same key).

- `load_document` / `store_document`: the whole document, for the rare whole-document paths (retry
  reset, adoption, recovery). They back `PlanGenerationJob.candidate_checkpoint_json`.
- `read_entry` / `write_entry`: one entry, for the running pipeline: one row read or written, one value
  decrypted or encrypted.
- `poll_document`: what a poll needs (every entry's state; the record of an uncertain dispatch), with
  no evidence or registry snapshot and no completed answer decrypted.
"""

from __future__ import annotations

from typing import Any

UNCERTAIN_STATES = frozenset({"pending", "interrupted"})


def _model():
    from app.models.plan_generation_checkpoint_entry import PlanGenerationCheckpointEntry

    return PlanGenerationCheckpointEntry


def _state(value: Any) -> str | None:
    state = value.get("state") if isinstance(value, dict) else None
    return str(state)[:40] if isinstance(state, str) else None


def _header(document: dict[str, Any]) -> dict[str, Any]:
    return {**{k: v for k, v in document.items() if k != "entries"}, "entries": {}}


def merged(header: Any, rows: list[tuple[str, Any]]) -> dict[str, Any] | None:
    """The document from its header and its entry rows (key, value)."""
    if header is None and not rows:
        return None
    document = dict(header or {})
    entries = dict(document.get("entries") or {})
    for key, value in rows:
        entries[key] = value
    document["entries"] = entries
    return document


def load_document(job: Any) -> dict[str, Any] | None:
    from sqlalchemy.orm import object_session

    header = job._checkpoint_header
    session = object_session(job)
    if session is None or job.id is None:
        return merged(header, [])
    Entry = _model()
    # Read your own writes. SessionLocal does not autoflush, so an entry this
    # session changed and has not flushed was read back as the DATABASE had it:
    # a doctor's Retry reconciled a late receipt (store_document marked the entry
    # complete), the reset step re-read the document, got the old 'pending'
    # entry, and stored that over the reconciliation -- the job was requeued
    # with its confirmed answer forgotten (measured on PostgreSQL 2026-10-05,
    # tests/features/plan_generation/api/test_unresolved_dispatch_admission.py).
    if any(isinstance(obj, Entry) and obj.job_id == job.id for obj in (*session.new, *session.dirty)):
        session.flush()
    rows = session.query(Entry.entry_key, Entry.value).filter(Entry.job_id == job.id).order_by(Entry.id).all()
    return merged(header, [(key, value) for key, value in rows])


def store_document(job: Any, document: dict[str, Any] | None) -> None:
    """Store a whole document: the header on the job, one row per entry.

    Rows are updated in place, added or deleted by key (never delete-then-insert,
    which the unit of work would order as insert-then-delete and collide on the
    unique key). A job not yet in a session keeps its entries in the header; the
    readers merge both.
    """
    from sqlalchemy.orm import object_session

    session = object_session(job)
    if session is None or job.id is None:
        job._checkpoint_header = document
        return
    Entry = _model()
    existing = {row.entry_key: row for row in session.query(Entry).filter(Entry.job_id == job.id).all()}
    entries = dict((document or {}).get("entries") or {})
    for key, value in entries.items():
        row = existing.pop(key, None)
        if row is None:
            session.add(Entry(job_id=job.id, entry_key=key, state=_state(value), value=value))
        else:
            row.value = value
            row.state = _state(value)
    for row in existing.values():
        session.delete(row)
    job._checkpoint_header = None if document is None else _header(document)


def read_entry(db: Any, job_id: str, header: Any, key: str) -> Any:
    Entry = _model()
    row = db.query(Entry.value).filter(Entry.job_id == job_id, Entry.entry_key == key).one_or_none()
    if row is not None:
        return row[0]
    return ((header or {}).get("entries") or {}).get(key)


def write_entry(db: Any, job_id: str, key: str, value: dict[str, Any]) -> None:
    Entry = _model()
    row = db.query(Entry).filter(Entry.job_id == job_id, Entry.entry_key == key).one_or_none()
    if row is None:
        db.add(Entry(job_id=job_id, entry_key=key, state=_state(value), value=value))
    else:
        row.value = value
        row.state = _state(value)


def poll_document(db: Any, job_id: str, header: Any) -> dict[str, Any] | None:
    """Every entry's state, and the full record only of an uncertain llm dispatch.

    One statement: the value column is selected only for an uncertain llm row
    (a CASE yields NULL otherwise), so nothing else is decrypted.
    """
    from sqlalchemy import and_, case, type_coerce

    from app.core.encryption import EncryptedJSON

    Entry = _model()
    uncertain_value = type_coerce(
        case(
            (and_(Entry.entry_key.like("llm:%"), Entry.state.in_(tuple(UNCERTAIN_STATES))), Entry.value),
            else_=None,
        ),
        EncryptedJSON(),
    )
    rows = (
        db.query(Entry.entry_key, Entry.state, uncertain_value)
        .filter(Entry.job_id == job_id)
        .order_by(Entry.id)
        .all()
    )
    return merged(header, [(key, value if value is not None else {"state": state}) for key, state, value in rows])
