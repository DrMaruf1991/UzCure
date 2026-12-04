#!/usr/bin/env python3
"""Fill `evidence_cache` with the answers the plan-generation retriever actually asks for.

WHY THIS EXISTS, measured 2026-09-04 against the local stack.

`evidence_cache` held 419 rows and no generation started from the local UI had
ever produced a plan. The rows were not wrong keys — the key the failing lookup
built and the key in the table were byte-identical:

    retrieval key 653e24cf777c72d4e0d2a25fab863e5d
    seeded key    653e24cf777c72d4e0d2a25fab863e5d
      condition 'poststroke dysphagia aspiration'
      intervention 'clinical practice guideline'   result_count = 0

The rows were EMPTY, because the previous seeding asked PubMed a different
question than the retriever asks and stored the answer under the retriever's key:

  * scope. `ingest_from_pubmed` left `restrict_to_rehab` at its default True, so
    every seeded query carried `(rehabilitation OR physical therapy) AND`.
    `PubMedEvidenceRetriever._search_pubmed` switches that clause OFF for every
    domain except `exercise`. Same condition, same intervention, live NCBI:
    with the clause 0 results, without it 1.
  * relaxation. The retriever walks `condition_candidates()` most-specific-first
    and stops at the first form that returns anything ("Empagliflozin volume
    depletion orthostat" 0 -> "Empagliflozin volume depletion" 2 -> "Empagliflozin
    volume" 10). The seeder searched the raw narrative once and stored its zero.
  * failure. A 429 comes back from `PubMedService.search` as `([], audit)`, and
    the old ingest stored that as a row saying no literature exists.

An empty row is a MISS, so every one of those pairs went to live NCBI during the
generation, and the burst earned the 429 that killed the run. Nothing here
weakens a gate: the fail-closed path is untouched, the cache is simply made to
hold the answer.

The fix is to stop re-deriving the query. This drives `PubMedEvidenceRetriever`
itself with its cache and guideline tiers unwired, so what gets stored is exactly
what a live retrieval would have returned — including the relaxation ladder and
the title filter — and stores it through `store_evidence_rows`, which writes the
same key the retriever reads.

With LLM_FIXTURE_MODE on, the pipeline reads no evidence cache at all
(`fixture_provider.FixtureEvidenceRetriever`), so every path below is for a run
with fixture mode off.

USAGE

    # a database that was just rebuilt: the cache cannot say what it needs yet
    python ops/seed_local_evidence_cache.py --from-patients --apply

    # re-seed every (condition, domain) pair already known to the cache
    python ops/seed_local_evidence_cache.py --from-cache --apply

    # one pair
    python ops/seed_local_evidence_cache.py --condition "poststroke dysphagia aspiration" \\
        --domain safety_policy --apply

Dry-run by default: it prints the pairs and touches neither NCBI nor the table.
Local only either way: `require_local_database` refuses a production ENVIRONMENT
or a database host that is not this machine's.
"""

from __future__ import annotations

import argparse
import asyncio
import os
import sys
from dataclasses import asdict

from app.features.plan_generation.application.ports import EvidenceArticle, EvidenceQuery
from app.features.plan_generation.infrastructure.evidence_retriever import (
    _DOMAIN_INTERVENTION,
    EvidenceUnavailable,
    PubMedEvidenceRetriever,
    _intervention_for,
)
from app.services.cached_evidence_store import _make_lookup_key, store_evidence_rows

DOMAINS = tuple(_DOMAIN_INTERVENTION)


# The environments this codebase itself calls "not production" — the same set
# `Settings.validate_fixture_mode` accepts before it will let LLM_FIXTURE_MODE
# exist at all.
_LOCAL_ENVIRONMENTS = frozenset({"development", "dev", "local", "test", "testing"})

# A managed database is always reached by a dotted name. A loopback address, or
# a bare single-label host, is a compose service or a container alias.
_LOOPBACK_HOSTS = frozenset({"localhost", "127.0.0.1", "::1", "host.docker.internal"})


def require_local_database() -> str:
    """Refuse to touch anything but a local development database. Returns host/db.

    `ops/local_generation_probe.py` refuses a non-loopback `--base-url` for the
    same reason, and this is the script that WRITES. Its rows are not neutral:
    `evidence_cache.condition` is a global, unencrypted, non-tenant-scoped column
    shared by every clinic (app/models/evidence_cache.py), and the conditions a
    run demands are case fingerprints. Pointed at a shared database by an
    inherited DATABASE_URL — which the runbook's `docker exec` invocations make
    an easy mistake — this would write one clinic's patient-derived text into
    every clinic's cache and drive a sustained live NCBI burst from a production
    process.

    The probe's literal loopback test does not transfer: the runbook runs this
    INSIDE the backend container, where the URL names the compose service
    `postgres`. So the test is the pair that actually distinguishes a local
    stack — a non-production ENVIRONMENT, and the host of the engine that
    `SessionLocal` writes through.
    """
    from app.db.database import app_engine

    environment = (os.environ.get("ENVIRONMENT") or "production").strip().lower()
    url = app_engine.url
    host = (url.host or "").lower()
    where = f"{host or '(no host)'}/{url.database}"

    if environment not in _LOCAL_ENVIRONMENTS:
        raise SystemExit(
            f"refusing to run with ENVIRONMENT={environment!r} (database {where}): "
            "this script writes patient-derived condition text into a cache table "
            "that every clinic shares, and drives a live NCBI burst doing it"
        )
    if host not in _LOOPBACK_HOSTS and "." in host:
        raise SystemExit(
            f"refusing to run against database host {host!r} ({where}): only a "
            "loopback address or a single-label container alias is a local "
            "database, and every managed database is a dotted name"
        )
    return where


def _article_to_cache_row(article: EvidenceArticle) -> dict:
    """Serialise to the shape `_cache_results_to_articles` reads back.

    `passage` becomes `abstract` because that is the key the reader looks for,
    and a row without it is dropped on read — a stored article with no passage
    is a row that will silently vanish at retrieval time.
    """
    row = asdict(article)
    row["abstract"] = article.passage
    # NO `decay_status` HERE. PubMedService grades an article
    # current / warn / downgraded / excluded, and `EvidenceArticle` carries none
    # of it, so this function has no decay verdict to write. Stamping "current"
    # said one anyway, in a shared column, next to production rows written from
    # `to_dict()` that carry the honest value — a `warn` article filed as
    # current. Absence is not a downgrade: the reader defaults a missing
    # `decay_status` to "current" (`_cache_results_to_articles`) and only ever
    # filters "excluded", which the live path already dropped before returning.
    row.pop("passage", None)
    row.pop("query_ids", None)
    row.pop("domain", None)
    row.pop("source", None)
    return row


def pairs_from_cache(db) -> list[tuple[str, str, str]]:
    """Every (condition, domain) the cache already claims to cover.

    The table's own `condition` column is the record of what previous runs
    demanded, so re-seeding it needs no separate list to drift out of date.
    """
    from app.models.evidence_cache import EvidenceCache

    # A live write-through row holds its lookup key where a condition would be
    # (store_evidence_rows(store_text=False)); re-asking PubMed for a hex digest
    # in every domain only spends NCBI calls. Filtered here, not in SQL, so a
    # row with a NULL source is still read.
    conditions = sorted(
        {
            (condition or "").strip()
            for condition, source in db.query(EvidenceCache.condition, EvidenceCache.source)
            .distinct()
            .all()
            if source != "live" and (condition or "").strip()
        }
    )
    # The intervention is left empty on this path on purpose: the table records
    # what a previous run demanded by CONDITION, and re-deriving a drug clause
    # from a stored row would invent a medication list.
    return [(condition, domain, "") for condition in conditions for domain in DOMAINS]


def pairs_from_patients(db) -> list[tuple[str, str, str]]:
    """What THIS database's own patients will demand, for a cache with nothing in it.

    `--from-cache` reads its work list out of the table it is meant to fill, so a
    database that was just rebuilt — the reader this runbook opens by naming —
    gets an empty list and exit 1. That left the procedure with no first step and
    the working local cache depending on state nothing documented could recreate.

    A hardcoded list would not have fixed it: the key a run looks up is built
    from the CONDITION the interpretation stage emits, and on the local fixture
    stack that is the patient's own diagnosis cut to the first four Latin words
    (`fixture_provider._subject_terms`, the same function the running pipeline
    uses). So the bootstrap is computed from the same source the run reads,
    which is the only way it lands on the same key. Verified against a live run
    on 2026-09-04: patient 4's diagnosis produced the demand line
    `condition=Rotator cuff repair six`, and this returns exactly that string.

    Nothing is copied into the repository: these conditions are read out of the
    local database at run time, which is also why `require_local_database` has
    to have passed before this is called.

    The intervention is left empty, as on `--from-cache`: a drug clause carries
    the patient's medications and the ones welded onto a live key come from the
    run, not from this table.
    """
    from app.features.plan_generation.infrastructure.fixture_provider import _subject_terms
    from app.models.patient import Patient

    conditions: list[str] = []
    for (diagnosis,) in db.query(Patient.diagnosis).all():
        terms = " ".join(_subject_terms(f'"diagnosis": "{diagnosis or ""}"'))
        if terms and terms not in conditions:
            conditions.append(terms)
    return [(condition, domain, "") for condition in conditions for domain in DOMAINS]


async def seed_pair(
    db,
    retriever: PubMedEvidenceRetriever,
    condition: str,
    domain: str,
    intervention: str = "",
) -> tuple[str, int]:
    """Retrieve one pair live and store it. Returns (outcome, article count).

    `intervention`, when the caller has it, is stored VERBATIM as the second
    half of the cache key. Rebuilding it from the domain drops the drugs that
    `_intervention_for` welds onto a drug-interaction clause, and a row filed
    under the bare clause is one the retriever never asks for.
    """
    query = EvidenceQuery(condition=condition, domain=domain)
    intervention = intervention or _intervention_for(query)
    try:
        articles = await retriever.retrieve(query)
    except EvidenceUnavailable as e:
        # NCBI could not answer. Storing this as an empty row is the defect this
        # script exists to undo, so store nothing and report the gap.
        print(f"  GAP      {domain:22} {condition[:64]}  ({e})", file=sys.stderr)
        return "gap", 0

    rows = [_article_to_cache_row(a) for a in articles]
    store_evidence_rows(db, condition, intervention, rows, source="pubmed")
    return ("seeded" if rows else "empty"), len(rows)


async def run(args: argparse.Namespace) -> int:
    # Before the session, not after: the refusal has to happen while the only
    # thing at stake is this process.
    where = require_local_database()
    print(f"database {where}", file=sys.stderr)

    from app.db.database import SessionLocal

    db = SessionLocal()
    try:
        if args.from_cache:
            pairs = pairs_from_cache(db)
        elif args.from_patients:
            pairs = pairs_from_patients(db)
        else:
            # Three parts, like every other source. Building a 2-tuple here made
            # `--condition` — the runbook's own one-pair command — die on the
            # unpack below.
            domains = [args.domain] if args.domain else list(DOMAINS)
            pairs = [(args.condition, domain, "") for domain in domains]

        if not pairs:
            print(
                "no (condition, domain) pairs to seed"
                + (
                    " — the cache is empty, so it cannot say what to seed. "
                    "Start with --from-patients."
                    if args.from_cache
                    else ""
                ),
                file=sys.stderr,
            )
            return 1

        print(f"{len(pairs)} pairs", file=sys.stderr)
        if not args.apply:
            for condition, domain, intervention in pairs:
                clause = intervention or _DOMAIN_INTERVENTION[domain]
                key = _make_lookup_key(condition, clause)
                print(f"  {key}  {domain:22} {clause:34} {condition}")
            print("dry run — pass --apply to fetch and store", file=sys.stderr)
            return 0

        # No cache tier and no guideline tier: this must reproduce the LIVE path
        # byte for byte, and a cache tier here would let the rows it is fixing
        # answer for themselves. A fresh retriever per pair, because the run memo
        # is deliberately job-scoped and re-seeding is not one job.
        counts = {"seeded": 0, "empty": 0, "gap": 0}
        articles_total = 0
        for index, (condition, domain, intervention) in enumerate(pairs, start=1):
            outcome, count = await seed_pair(
                db, PubMedEvidenceRetriever(), condition, domain, intervention
            )
            counts[outcome] += 1
            articles_total += count
            print(
                f"[{index}/{len(pairs)}] {outcome:6} {count:3}  {domain:22} {condition[:60]}",
                file=sys.stderr,
            )
            # The shared NcbiRateLimiter already spaces individual requests, and
            # it was not enough: a seeding pass is a sustained burst and NCBI
            # answered 429 anyway. This is the pause between PAIRS, which is
            # what the limiter cannot see.
            await asyncio.sleep(args.pause)

        print(
            f"seeded={counts['seeded']} empty={counts['empty']} gap={counts['gap']} "
            f"articles={articles_total}",
            file=sys.stderr,
        )
        # A gap is the only outcome that leaves the cache unable to answer: an
        # empty row is a real "PubMed found nothing" and is stored as one.
        return 1 if counts["gap"] else 0
    finally:
        db.close()


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    src = ap.add_mutually_exclusive_group(required=True)
    src.add_argument(
        "--from-cache", action="store_true", help="re-seed every condition in the table"
    )
    src.add_argument(
        "--from-patients",
        action="store_true",
        help="seed what this database's own patients will demand; use on a rebuilt database",
    )
    src.add_argument("--condition", help="one condition")
    ap.add_argument("--domain", choices=DOMAINS, help="with --condition; default all domains")
    ap.add_argument("--pause", type=float, default=1.0, help="seconds between pairs (NCBI 429s)")
    ap.add_argument("--apply", action="store_true", help="fetch from NCBI and write rows")
    return asyncio.run(run(ap.parse_args()))


if __name__ == "__main__":
    raise SystemExit(main())
