"""PAID, ONE-OFF: embed the 2,461 registry search documents and the acceptance
queries with a real embedding model, for the offline recall evaluation.

Writes a JSON vectors file OUTSIDE the repository (refused inside it), which
`python -m scripts.registry_retrieval_eval --vectors FILE` reads offline.

Every request is ledgered (`retrieval_embedding_calls`, purpose
registry_embedding / query_embedding) under an embedding run, passes the
REAL_API_GATE, and needs explicit confirmation:

    DEPLOYMENT_CLASS=local REAL_API_GATE=on \\
    REAL_API_PURPOSE="registry retrieval recall@k on real embeddings" \\
    REAL_API_RUN_ID=registry-eval-1 \\
    REAL_API_EXPECTED="<=21 embedding requests, ~0.7M input tokens" \\
    REAL_API_WHY_NOT_OFFLINE="semantic recall cannot be measured with fixture vectors" \\
    OPENAI_API_KEY=... DATABASE_URL=<a database with the v1180 ledger table> \\
    python -m scripts.embed_registry_eval_vectors --model <embedding model id> \\
        --usd-per-mtok <list price> --out <path outside the repo>/registry-eval-vectors.json --confirm-paid

Without --confirm-paid it prints the token estimate (tiktoken, offline) and
exits without any request.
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


def _estimate_tokens(texts: list[str]) -> int:
    import tiktoken

    encoding = tiktoken.get_encoding("cl100k_base")
    return sum(len(encoding.encode(t)) for t in texts)


async def _embed(model: str, usd_per_mtok: float | None, documents: dict[str, str], queries: list[str]):
    from app.features.plan_generation.application import call_ledger
    from app.features.plan_generation.application.ports import (
        QUERY_EMBEDDING_PURPOSE,
        REGISTRY_EMBEDDING_PURPOSE,
    )
    from app.features.plan_generation.infrastructure.embedding_provider import (
        OpenAIEmbeddingProvider,
        RecordingEmbeddingProvider,
        _openai_credential,
    )
    from app.features.plan_generation.infrastructure.llm_factory import _shared_openai_client
    from app.features.plan_generation.infrastructure.registry_vector_store import REFRESH_BATCH_SIZE

    key = _openai_credential()
    provider = RecordingEmbeddingProvider(
        OpenAIEmbeddingProvider(model=model, client=_shared_openai_client(key) if key else None),
        provider_name="openai",
        usd_per_mtok=usd_per_mtok,
    )
    call_ledger.begin_embedding_run("registry-eval-vectors")
    try:
        ids = sorted(documents)
        vectors: dict[str, list[float]] = {}
        for start in range(0, len(ids), REFRESH_BATCH_SIZE):
            chunk = ids[start : start + REFRESH_BATCH_SIZE]
            out = await provider.embed([documents[i] for i in chunk], purpose=REGISTRY_EMBEDDING_PURPOSE)
            vectors.update(zip(chunk, out))
        query_vectors = await provider.embed(queries, purpose=QUERY_EMBEDDING_PURPOSE)
        return vectors, dict(zip(queries, query_vectors))
    finally:
        call_ledger.end_embedding_run()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--model", required=True, help="embedding model id on the admitted OpenAI account")
    parser.add_argument("--usd-per-mtok", type=float, default=None)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--confirm-paid", action="store_true")
    args = parser.parse_args(argv)

    out = args.out.resolve()
    if ROOT in out.parents:
        parser.error("--out must be outside the repository (vectors are measurement data, not source)")

    from app.features.plan_generation.infrastructure.registry_search_document import (
        PREPROCESSING_VERSION,
        repository_registry_rows,
        search_document,
    )
    from scripts.registry_retrieval_eval import acceptance

    documents = {row.exercise_id: search_document(row) for row in repository_registry_rows()}
    queries = [case["need"] for case in acceptance()]
    tokens = _estimate_tokens(list(documents.values()) + queries)
    print(json.dumps({
        "documents": len(documents),
        "queries": len(queries),
        "estimated_input_tokens_cl100k": tokens,
        "requests": -(-len(documents) // 128) + 1,
        "preprocessing_version": PREPROCESSING_VERSION,
    }))
    if not args.confirm_paid:
        print("not sent: pass --confirm-paid to make the paid requests")
        return 0
    vectors, query_vectors = asyncio.run(_embed(args.model, args.usd_per_mtok, documents, queries))
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps({
        "model": args.model,
        "preprocessing_version": PREPROCESSING_VERSION,
        "documents": vectors,
        "queries": query_vectors,
    }), encoding="utf-8")
    print(f"wrote {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
