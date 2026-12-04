"""Delete contentless ("chala") doctor journal-feed rows.

The ingestion worker used to persist a row even when the LLM enrichment failed
and the article had no abstract, leaving only a title + PubMed link. The worker
now skips those, but pre-existing rows must be removed so the doctor never sees
an empty detail. Safe: a deleted article is re-fetched on the next ingestion.

Run:
    ./venv/bin/python -m app.scripts.cleanup_incomplete_journal_feed         # dry-run
    ./venv/bin/python -m app.scripts.cleanup_incomplete_journal_feed --apply  # delete
"""

from __future__ import annotations

import sys

from sqlalchemy import or_

from app.db.database import SessionLocal
from app.models.doctor_journal_feed import DoctorJournalFeed


def main(apply: bool) -> None:
    db = SessionLocal()
    try:
        q = db.query(DoctorJournalFeed).filter(
            or_(
                DoctorJournalFeed.summary_html_en.is_(None),
                DoctorJournalFeed.summary_html_en == "",
            )
        )
        count = q.count()
        print(f"incomplete journal-feed rows: {count}")
        if not apply:
            print("dry-run — pass --apply to delete")
            return
        deleted = q.delete(synchronize_session=False)
        db.commit()
        print(f"deleted: {deleted}")
    finally:
        db.close()


if __name__ == "__main__":
    main(apply="--apply" in sys.argv)
