"""Offline recall@k of registry retrieval on the acceptance set. No network, no cost.

    python -m scripts.registry_retrieval_eval [--vectors PATH] [--k 1 3 5 10 20 40]

Three paths over the same 2,461 reviewed registry rows (repository files):

* `pool_for`      — today's lexical pool (exercise_repo.SqlExerciseRepo.pool_for),
                    the need given as its functional target, run on an in-memory
                    index snapshot; the pool limit is k.
* `hybrid_fixture`— the hybrid service with the deterministic fixture embedder.
                    Fixture vectors are hashed words: this measures plumbing only.
* `hybrid_real`   — the hybrid service with REAL embeddings, only when --vectors
                    names a file written by scripts/embed_registry_eval_vectors.py.

* `judged_needs`  — 44 blind-judged needs (tests/fixtures/registry_retrieval_judged_needs_2026-10-05.json):
                    the engine's ranking against equal-weight RRF of the same arms and the lexical arm;
                    real embeddings only when --vectors also holds the 44 query vectors.

recall@k = share of needs with at least one acceptable id in the top k;
coverage@k = mean share of each need's acceptable ids found in the top k.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

ACCEPTANCE = ROOT / "tests" / "fixtures" / "registry_retrieval_acceptance_2026-10-04.json"
JUDGED = ROOT / "tests" / "fixtures" / "registry_retrieval_judged_needs_2026-10-05.json"
DEFAULT_K = (1, 3, 5, 10, 20, 40)


def acceptance() -> list[dict[str, Any]]:
    return json.loads(ACCEPTANCE.read_text(encoding="utf-8"))["needs"]


def score(ranked: list[list[str]], needs: list[dict[str, Any]], ks=DEFAULT_K) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for k in ks:
        hits = [bool(set(r[:k]) & set(n["acceptable_ids"])) for r, n in zip(ranked, needs)]
        coverage = [len(set(r[:k]) & set(n["acceptable_ids"])) / len(n["acceptable_ids"]) for r, n in zip(ranked, needs)]
        out[f"recall@{k}"] = round(sum(hits) / len(needs), 4)
        out[f"coverage@{k}"] = round(sum(coverage) / len(needs), 4)
    out["first_acceptable_rank"] = [
        next((i + 1 for i, x in enumerate(r) if x in n["acceptable_ids"]), None) for r, n in zip(ranked, needs)
    ]
    return out


# ── today's lexical pool, offline ──────────────────────────────────────────


class _OfflineDb:
    """The two reads pool_for makes, answered from in-memory rows."""

    def __init__(self, rows: dict[str, Any]):
        self._rows = rows
        self._wanted: list[str] = []

    def query(self, *_):
        return self

    def filter(self, *criteria):
        for criterion in criteria:
            value = getattr(getattr(criterion, "right", None), "value", None)
            if isinstance(value, (list, tuple)):
                self._wanted = list(value)
        return self

    def all(self):
        return [self._rows[i] for i in self._wanted if i in self._rows]

    def rollback(self):
        return None


def pool_for_rankings(rows, needs: list[str], limit: int, *, specialties: list[str] | None = None) -> list[list[str]]:
    """Today's `pool_for`, each need as its only functional target, pool size `limit`.

    `specialties=None` gives the need alone (no population context: pool_for then
    admits only an exact maintained identity). Passing every registry specialty is
    the most favourable lexical setting: every row counts as this case's population,
    so any row carrying half the phrase's registry-weighted words is admitted.
    """
    from app.features.plan_generation.application.ports import RegistryExercise
    from app.features.plan_generation.infrastructure import exercise_repo
    from app.services.registry_clinical_metadata import metadata_by_id

    metadata = metadata_by_id()  # S9c: the database registry's pinned metadata, never the Python seed registries
    library = {}
    for row in rows:
        extra = metadata.get(row.exercise_id) or {}
        library[row.exercise_id] = SimpleNamespace(
            exercise_id=row.exercise_id,
            canonical_name=row.canonical_name,
            applicable_conditions=list(extra.get("applicable_conditions") or []),
            specialty=row.specialty,
            body_system=extra.get("body_system") or "",
            body_region=row.body_region,
            aliases=list(row.aliases),
            display_name=dict(row.names),
        )
    repo = exercise_repo.SqlExerciseRepo(_OfflineDb(library))
    # The index snapshot in the repository's own order (quality, difficulty, id:
    # every row carries the same quality and no difficulty, so id order).
    repo._snapshot = tuple(exercise_repo._IndexRow.of(library[i]) for i in sorted(library))
    # Evaluate the same registry identity eligibility used by generation reads.
    import csv

    from app.core.registry_identity import IdentityRow, identity_report

    with (Path(__file__).resolve().parents[1] / "data" / "registry-import" / "exercise_registry_v5_2461.csv").open(
        encoding="utf-8-sig"
    ) as fh:
        safety = {r["ExerciseID"]: (r["SafetyLevel"] or None) for r in csv.DictReader(fh)}
    identity = identity_report(
        IdentityRow(i, library[i].canonical_name, library[i].specialty, safety.get(i)) for i in sorted(library)
    )
    repo._identity = identity
    repo._snapshot = tuple(r for r in repo._snapshot if r.exercise_id not in identity.withheld_ids)
    original = exercise_repo._row_to_registry

    def _minimal(row):
        return RegistryExercise(
            exercise_id=row.exercise_id, canonical_name=row.canonical_name, display_name_uz=None,
            display_name_ru=None, display_name_en=None, specialty=row.specialty, body_region=row.body_region,
            category=None, default_sets=None, default_reps=None, contraindications=[], has_verified_video=False,
            video_url=None,
        )

    exercise_repo._row_to_registry = _minimal
    try:
        async def run():
            out = []
            for need in needs:
                pool = await repo.pool_for(
                    specialties=list(specialties or []), condition_keywords=[], functional_targets=[need], limit=limit
                )
                out.append([r.exercise_id for r in pool])
            return out

        return asyncio.run(run()) if not _in_loop() else _run_in_thread(run)
    finally:
        exercise_repo._row_to_registry = original


def _in_loop() -> bool:
    try:
        asyncio.get_running_loop()
        return True
    except RuntimeError:
        return False


def _run_in_thread(factory):
    import concurrent.futures

    with concurrent.futures.ThreadPoolExecutor(1) as pool:
        return pool.submit(lambda: asyncio.run(factory())).result()


# ── hybrid ─────────────────────────────────────────────────────────────────


class _MemoryVectors:
    """Vectors embedded from exactly these rows' present search documents."""

    def __init__(self, model: str, vectors: dict[str, list[float]], rows=()):
        from app.features.plan_generation.infrastructure.registry_search_document import content_sha256

        self._model = model
        self._vectors = vectors
        self._hashes = {row.exercise_id: content_sha256(row) for row in rows if row.exercise_id in vectors}

    def vectors(self, *, model: str, version: str = "") -> dict[str, list[float]]:
        return self._vectors if model == self._model else {}

    def stored_hashes(self, *, model: str, version: str = "") -> dict[str, str]:
        return self._hashes if model == self._model else {}


class PrecomputedQueryEmbedder:
    """Answers query embeddings from a saved file; never touches the network."""

    def __init__(self, model: str, queries: dict[str, list[float]]):
        self.model = model
        self._queries = queries
        self.seen: list[list[str]] = []

    async def embed(self, texts: list[str], *, purpose: str) -> list[list[float]]:
        self.seen.append(list(texts))
        return [self._queries[t] for t in texts]


async def _sync(fn):
    return fn()


def hybrid_rankings(rows, needs: list[str], *, embedder, vectors: dict[str, list[float]], top_k: int):
    from app.features.plan_generation.infrastructure.registry_retrieval import RegistryRetrievalService
    from app.features.plan_generation.infrastructure.registry_search_document import StaticRegistryRowSource

    service = RegistryRetrievalService(
        rows=StaticRegistryRowSource(rows),
        vectors=_MemoryVectors(embedder.model, vectors, rows) if embedder is not None else None,
        embedder=embedder,
        top_k=top_k,
        run_sync=_sync,
    )

    async def run():
        return await service.retrieve(needs)

    result = asyncio.run(run()) if not _in_loop() else _run_in_thread(run)
    return [[c.exercise_id for c in n.candidates] for n in result.needs], result.audit


def wired_rankings(rows, needs: list[str], *, top_k: int, plan_language: str | None = "en"):
    """The WIRED path (SPEC-ORCHESTRATOR): the needs as Call 1's `retrieval_needs`, through
    `retrieve_registry_by_need` exactly as SqlExerciseRepo.registry_by_need calls it, with no
    embedding provider (the lexical-only arm the pipeline falls back to and discloses)."""
    from app.features.plan_generation.infrastructure.registry_retrieval import (
        RegistryRetrievalService,
        retrieve_registry_by_need,
    )
    from app.features.plan_generation.infrastructure.registry_search_document import StaticRegistryRowSource

    service = RegistryRetrievalService(
        rows=StaticRegistryRowSource(rows), vectors=None, embedder=None, top_k=top_k, run_sync=_sync
    )
    known = {row.exercise_id for row in rows}

    async def load_rows(ids):
        return {i: i for i in ids if i in known}

    async def run():
        return await retrieve_registry_by_need(
            service,
            [{"need_id": f"n{i}", "query": need, "origin_ids": []} for i, need in enumerate(needs)],
            plan_language=plan_language,
            load_rows=load_rows,
            provider_state="unavailable:not_configured",
        )

    found = asyncio.run(run()) if not _in_loop() else _run_in_thread(run)
    return [[c["exercise_id"] for c in need["candidates"]] for need in found["needs"]], found["audit"]


def fixture_vectors(rows, embedder) -> dict[str, list[float]]:
    from app.features.plan_generation.infrastructure.registry_search_document import search_document

    return {row.exercise_id: embedder.vector(search_document(row)) for row in rows}


def load_real_vectors(path: Path) -> tuple[str, dict[str, list[float]], dict[str, list[float]], str]:
    data = json.loads(path.read_text(encoding="utf-8"))
    return data["model"], data["documents"], data["queries"], data["preprocessing_version"]


def evaluate(ks=DEFAULT_K, vectors_path: Path | None = None) -> dict[str, Any]:
    from app.features.plan_generation.infrastructure.embedding_provider import FixtureEmbeddingProvider
    from app.features.plan_generation.infrastructure.registry_search_document import (
        PREPROCESSING_VERSION,
        repository_registry_rows,
    )

    rows = repository_registry_rows()
    cases = acceptance()
    needs = [c["need"] for c in cases]
    depth = max(ks)
    report: dict[str, Any] = {"registry_rows": len(rows), "needs": len(needs), "k": list(ks)}

    # pool_for's pool is limit-dependent (coverage first, then spare fill), so
    # each k is its own run with limit=k.
    every_specialty = sorted({row.specialty for row in rows if row.specialty})
    for label, specialties in (("pool_for_need_alone", None), ("pool_for_all_specialties_in_scope", every_specialty)):
        lexical: dict[str, Any] = {}
        for k in ks:
            measured = score(pool_for_rankings(rows, needs, k, specialties=specialties), cases, (k,))
            lexical[f"recall@{k}"] = measured[f"recall@{k}"]
            lexical[f"coverage@{k}"] = measured[f"coverage@{k}"]
        lexical[f"first_acceptable_rank_in_pool_of_{depth}"] = score(
            pool_for_rankings(rows, needs, depth, specialties=specialties), cases, (depth,)
        )["first_acceptable_rank"]
        report[label] = lexical

    lexical_arm, _ = hybrid_rankings(rows, needs, embedder=None, vectors={}, top_k=depth)
    report["hybrid_lexical_arm_only"] = score(lexical_arm, cases, ks)
    wired, wired_audit = wired_rankings(rows, needs, top_k=depth, plan_language="en")
    report["wired_registry_by_need_lexical_en"] = {
        **score(wired, cases, ks),
        "vector_state": wired_audit["vector_state"],
        "eligible_rows": wired_audit["eligible_rows"],
        "note": "Call 1 needs -> retrieve_registry_by_need, plan language en, no embedding provider",
    }

    fixture = FixtureEmbeddingProvider()
    fixture_ranked, audit = hybrid_rankings(
        rows, needs, embedder=_FixtureAsync(fixture), vectors=fixture_vectors(rows, fixture), top_k=depth
    )
    report["hybrid_fixture"] = {**score(fixture_ranked, cases, ks), "vector_state": audit["vector_state"],
                                "note": "fixture vectors are hashed words: plumbing only, not semantic recall"}

    if vectors_path is not None and vectors_path.exists():
        model, documents, queries, version = load_real_vectors(vectors_path)
        if version != PREPROCESSING_VERSION:
            report["hybrid_real"] = {"error": f"vectors built with {version}, engine uses {PREPROCESSING_VERSION}"}
        else:
            real_ranked, audit = hybrid_rankings(
                rows, needs, embedder=PrecomputedQueryEmbedder(model, queries), vectors=documents, top_k=depth
            )
            report["hybrid_real"] = {**score(real_ranked, cases, ks), "model": model,
                                     "vector_state": audit["vector_state"]}
    else:
        report["hybrid_real"] = "not run: no vectors file (scripts/embed_registry_eval_vectors.py, paid)"
    report["judged_needs"] = evaluate_judged(rows, vectors_path, ks)
    return report


def judged() -> list[dict[str, Any]]:
    return json.loads(JUDGED.read_text(encoding="utf-8"))["needs"]


def _chunked(rows, needs: list[str], **kwargs) -> list[list[str]]:
    from app.features.plan_generation.infrastructure.registry_retrieval import MAX_NEEDS

    ranked: list[list[str]] = []
    for start in range(0, len(needs), MAX_NEEDS):
        ranked += hybrid_rankings(rows, needs[start:start + MAX_NEEDS], **kwargs)[0]
    return ranked


def hits(ranked: list[list[str]], relevant: list[set[str]], ks) -> dict[str, Any]:
    out: dict[str, Any] = {f"hit@{k}": sum(bool(set(r[:k]) & rel) for r, rel in zip(ranked, relevant)) for k in ks}
    out["first_relevant_rank"] = [next((i + 1 for i, x in enumerate(r) if x in rel), None)
                                  for r, rel in zip(ranked, relevant)]
    return out


def evaluate_judged(rows, vectors_path: Path | None, ks=DEFAULT_K) -> dict[str, Any]:
    """The 44 blind-judged needs: the ENGINE's ranking (RegistryRetrievalService) against the lexical arm and
    equal-weight RRF of the same two arms. hit@k = needs with a relevant row in the top k (strict; `lenient`
    also counts borderline)."""
    from app.features.plan_generation.infrastructure.registry_retrieval import (
        FUSION_DEPTH,
        reciprocal_rank_fusion,
    )
    from app.features.plan_generation.infrastructure.registry_search_document import PREPROCESSING_VERSION

    cases = judged()
    needs = [c["need"] for c in cases]
    strict = [set(c["relevant"]) for c in cases]
    lenient = [set(c["relevant"]) | set(c["borderline"]) for c in cases]
    depth = max(ks)
    lexical = _chunked(rows, needs, embedder=None, vectors={}, top_k=FUSION_DEPTH)
    out: dict[str, Any] = {"needs": len(needs), "lexical_only": {"strict": hits(lexical, strict, ks)}}
    if vectors_path is None or not vectors_path.exists():
        out["engine_real"] = "not run: no vectors file"
        return out
    model, documents, queries, version = load_real_vectors(vectors_path)
    missing = [n for n in needs if n not in queries]
    if version != PREPROCESSING_VERSION or missing:
        out["engine_real"] = {"error": f"vectors {version}; {len(missing)} judged needs have no query vector"}
        return out
    embedder = PrecomputedQueryEmbedder(model, queries)
    engine = _chunked(rows, needs, embedder=embedder, vectors=documents, top_k=depth)
    # Read FUSION_DEPTH deep, the engine's list IS the vector arm (it ranks FUSION_DEPTH rows by cosine).
    vector_arm = _chunked(rows, needs, embedder=embedder, vectors=documents, top_k=FUSION_DEPTH)
    rrf = []
    for vec, lex in zip(vector_arm, lexical):
        fused = reciprocal_rank_fusion([vec, lex])
        rrf.append(sorted(fused, key=lambda i: (-fused[i], i)))
    out["engine_real"] = {"model": model, "strict": hits(engine, strict, ks), "lenient": hits(engine, lenient, ks)}
    out["rrf_equal_same_arms"] = {"strict": hits(rrf, strict, ks), "lenient": hits(rrf, lenient, ks)}
    out["lexical_only"]["lenient"] = hits(lexical, lenient, ks)
    return out


class _FixtureAsync:
    def __init__(self, fixture):
        self.model = fixture.model
        self._fixture = fixture

    async def embed(self, texts, *, purpose):
        return [self._fixture.vector(t) for t in texts]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--vectors", type=Path, default=None)
    parser.add_argument("--k", type=int, nargs="+", default=list(DEFAULT_K))
    args = parser.parse_args(argv)
    print(json.dumps(evaluate(tuple(args.k), args.vectors), indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
