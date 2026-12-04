"""v1101_retire_wrong_scope_evidence_rows — the writer was fixed; the rows it
already wrote were still being served.

Until 2026-09-04 `ingest_from_pubmed` left `PubMedService.search`'s
`restrict_to_rehab` at its default True, welding
`(rehabilitation OR physical therapy) AND` onto every query it seeded. The
plan-generation retriever switches that clause OFF for every domain except
`exercise` (`_search_pubmed`: `restrict_to_rehab=(query.domain == "exercise")`),
and `_make_lookup_key` hashes condition + intervention only — the scope is not in
the key. So a row seeded for `drug interaction`, `dietary supplement`,
`diet therapy` or `clinical practice guideline` holds a real, PMID-bearing answer
to a rehabilitation-filtered question, sitting on the key of the unrestricted
question the retriever actually asks.

Deriving the scope from the intervention closed that at the WRITER. It closed
nothing at the READER: `store_evidence_rows` only ever upserts and only ever sets
`is_active=True`, and `bulk_ingest_common_conditions` refreshes only its own
rehabilitation-intervention list, so a non-exercise row is never rewritten. The
30-day freshness gate (`EVIDENCE_CACHE_MAX_AGE_DAYS`) was the only thing that
would ever have stopped one — a month of a drug-interaction claim grounded in
rehabilitation-filtered literature passing the hard PMID gate and reaching the
doctor as verified evidence.

WHAT THIS RETIRES: active, NON-EMPTY rows whose intervention the reader searches
unscoped, that existed before this revision ran. Every such row was written by
the old writer, because the fixed one ships with this migration.

  * Non-empty only. An empty row is already a miss at retrieval time — the
    retriever reads nothing out of it and falls through to the live sources — so
    retiring one changes no read. The non-empty row is the whole harm.
  * `is_active=False`, not DELETE. The next lookup misses and the retriever asks
    the live sources under the correct scope, which is the right answer; the row
    and its `condition` survive for `seed_local_evidence_cache --from-cache` to
    re-seed and for `store_evidence_rows` to revive on the next correct ingest.
  * The four terms are not restated here. `cached_evidence_store.rehab_scope_for`
    is the one definition of which interventions the reader reads unscoped, and a
    second copy of that list is precisely how the writer and the reader came to
    disagree.

COST, STATED PLAINLY: those pairs go to live NCBI until something re-ingests
them, and a burst of live NCBI calls is what earns the 429 this whole area
exists to avoid. `ops/RUNBOOK-local-generation.md` ("Rows written before the
scope fix") carries the refill command and the local caveat — on a stack whose
cache was already re-seeded through the FIXED path, those rows are correct and
this revision retires them anyway, because nothing distinguishes them from the
outside.

Workers already holding a row in the in-process L1 TTLCache keep serving it for
up to 30 minutes after this runs. Restart them if the retirement has to be
immediate.
"""

from datetime import datetime, timezone

import sqlalchemy as sa
from alembic import op
from sqlalchemy.orm import Session

from app.services.cached_evidence_store import retire_wrong_scope_rows

revision = "v1101_retire_wrong_scope_evidence_rows"
down_revision = "v1100_assert_current_plan_index_valid"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    if not sa.inspect(bind).has_table("evidence_cache"):
        return
    # Now, not a hardcoded date: everything in the table at this instant predates
    # the writer fix, which is deployed by the release that runs this revision.
    result = retire_wrong_scope_rows(
        Session(bind=bind), written_before=datetime.now(timezone.utc), apply=True
    )
    print(
        f"[v1101] retired {result['retired']} non-empty evidence_cache rows "
        f"written under the reader's wrong scope: {result['interventions']}"
    )


def downgrade() -> None:
    # Deliberately empty. Reactivating these rows restores answers to a question
    # the retriever does not ask, on the keys of the questions it does, which is
    # the defect this revision exists to end. Re-ingest through
    # `POST /api/admin/evidence-cache/ingest` or
    # `ops/seed_local_evidence_cache.py` instead; both revive the row in place.
    pass
