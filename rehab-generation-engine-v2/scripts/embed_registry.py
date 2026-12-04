"""Admin job: refresh the stored registry embeddings (incremental). PAID when run.

Embeds only offerable `exercise_library` rows whose search document changed
since their stored vector for PLAN_GENERATION_EMBEDDING_MODEL and the current
preprocessing version. Never per patient. Each batch is one ledgered request
(`retrieval_embedding_calls`, purpose registry_embedding) under an embedding
run, and passes the REAL_API_GATE.

    python -m scripts.embed_registry --run-id registry-2026-10-05 [--dry-run]

--dry-run reads the registry and the store, and reports how many rows would be
embedded, without any request.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


async def _run(run_id: str, dry_run: bool) -> dict:
    from app.db.database import SessionLocal
    from app.features.plan_generation.application import call_ledger
    from app.features.plan_generation.infrastructure.embedding_provider import build_embedding_provider
    from app.features.plan_generation.infrastructure.registry_search_document import (
        SqlRegistryRowSource,
        content_sha256,
    )
    from app.features.plan_generation.infrastructure.registry_vector_store import (
        RegistryVectorStore,
        refresh_registry_embeddings,
    )

    provider = build_embedding_provider()
    store = RegistryVectorStore()
    with SessionLocal() as db:
        rows = await SqlRegistryRowSource(db).rows()
    if dry_run:
        stored = store.stored_hashes(model=provider.model)
        changed = sum(1 for row in rows if stored.get(row.exercise_id) != content_sha256(row))
        return {"model": provider.model, "rows": len(rows), "would_embed": changed}
    call_ledger.begin_embedding_run(run_id)
    try:
        report = await refresh_registry_embeddings(rows, store=store, provider=provider)
    finally:
        call_ledger.end_embedding_run()
    return report.as_dict()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run-id", required=True)
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args(argv)
    print(json.dumps(asyncio.run(_run(args.run_id, args.dry_run)), default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
