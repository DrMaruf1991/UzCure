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
  * The four terms are FROZEN here (SPEC-X10, 2026-10-04). This revision first
    read them from `cached_evidence_store.rehab_scope_for` so that writer and
    reader shared one list. The plan retriever has since stopped scoping any
    domain (`_search_pubmed` searches every question unscoped), and the runtime
    list was a hardcoded clinical-domain table the owner spec forbids, so it is
    gone from app/. A migration must not change meaning when later code moves:
    the terms and the rule this revision applied are stated below exactly as
    they were, and the revision imports nothing from app/.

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
from typing import Any

import sqlalchemy as sa
from alembic import op

revision = "v1101_retire_wrong_scope_evidence_rows"
down_revision = "v1100_assert_current_plan_index_valid"
branch_labels = None
depends_on = None

# The intervention terms the plan-generation retriever read UNSCOPED when this
# revision was written, compared on the leading term because a drug-interaction
# clause carries the patient's medications welded on after " and ".
_UNSCOPED_AT_REVISION = frozenset(
    {
        "drug interaction",
        "dietary supplement",
        "diet therapy",
        "clinical practice guideline",
    }
)


def _read_unscoped(intervention: str) -> bool:
    term = (intervention or "").strip().lower()
    return term.split(" and ")[0].strip() in _UNSCOPED_AT_REVISION


def retire_wrong_scope_rows(bind: Any, *, written_before: datetime, apply: bool = False) -> dict[str, Any]:
    """Deactivate active, NON-EMPTY rows refreshed before `written_before` whose
    intervention the reader searched unscoped. Rows with a NULL `refreshed_at`
    are left alone. Writes only when `apply` is true."""
    scoped = (
        "is_active = :active AND result_count > 0 "
        "AND refreshed_at IS NOT NULL AND refreshed_at < :cutoff"
    )
    params = {"active": True, "cutoff": written_before}
    unscoped = sorted(
        {
            intervention
            for (intervention,) in bind.execute(
                sa.text(f"SELECT DISTINCT intervention FROM evidence_cache WHERE {scoped}"), params
            )
            if intervention and _read_unscoped(intervention)
        }
    )
    if not unscoped:
        return {"interventions": [], "retired": 0, "applied": False}
    names = sa.bindparam("names", expanding=True)
    retired = bind.execute(
        sa.text(f"SELECT COUNT(*) FROM evidence_cache WHERE {scoped} AND intervention IN :names").bindparams(names),
        {**params, "names": unscoped},
    ).scalar()
    if apply and retired:
        bind.execute(
            sa.text(
                f"UPDATE evidence_cache SET is_active = :inactive WHERE {scoped} AND intervention IN :names"
            ).bindparams(names),
            {**params, "inactive": False, "names": unscoped},
        )
    return {"interventions": unscoped, "retired": retired, "applied": bool(apply and retired)}


def upgrade() -> None:
    bind = op.get_bind()
    if not sa.inspect(bind).has_table("evidence_cache"):
        return
    # Now, not a hardcoded date: everything in the table at this instant predates
    # the writer fix, which is deployed by the release that runs this revision.
    result = retire_wrong_scope_rows(bind, written_before=datetime.now(timezone.utc), apply=True)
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
