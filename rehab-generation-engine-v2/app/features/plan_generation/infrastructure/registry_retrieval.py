"""Per-need registry lookup with conditional semantic retrieval.

Resolve exact stored exercise IDs through indexed SQL first, then complete
maintained names/aliases (Unicode casefold and whitespace normalization only).
Every need query that is not itself a stored ID is embedded, and the exact
cosine ranking precedes lexical matches. All rows remain subject to offerable,
source-language and explicit ID-exclusion contracts before any ranking.

An identity match establishes which registry record was requested, never its
clinical suitability (FIT-1). The identified row leads its need and ranked
alternatives fill the offer up to top_k: a single named row the author then
rejects left the need with nothing to choose (staging hip chair_transfer).
Author and verifier still judge every candidate against the patient context.
Partial lexical similarity is not a reason to skip semantic search; no
clinical score threshold, synonym list or disease rule is used.

CONDITION FIT (REG-1). Call 1 selects the patient's condition keys from the
registry's own condition vocabulary (`registry_targeting.condition_keywords`).
A row whose recorded `applicable_conditions` includes one of them is offered
first; a row that records none follows (unknown applicability ranks lower,
REG-3); a row recorded only for other conditions is offered only to fill a
need the first two cannot, and is named per candidate and in the audit as a
disclosed fallback. Rows applicable to the patient are also ranked on their
own, so a bounded ranking depth never hides them. Without any case key,
applicability is not assessed and nothing is reordered. The registry's
recorded applicability is the only clinical source read here.

Provider failures retain the lexical fallback and disclose degradation only
for queries that actually required semantic search. Query text stays out of
the audit; IDs, hashes, route counts and ranks make each decision inspectable.
"""

from __future__ import annotations

import hashlib
import json
import logging
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Protocol

from app.features.plan_generation.domain.retrieval_coverage import semantic_coverage

from app.features.plan_generation.application.ports import (
    QUERY_EMBEDDING_PURPOSE,
    EmbeddingProvider,
)
from app.features.plan_generation.application.registry_targeting import (
    TaskPhraseIndex,
    identity_words,
)
from app.features.plan_generation.infrastructure.registry_search_document import (
    PREPROCESSING_VERSION,
    PLAN_LANGUAGES,
    RegistryRowSource,
    RegistrySearchRow,
    content_sha256,
)

logger = logging.getLogger(__name__)

#: Reciprocal Rank Fusion constant (Cormack et al. 2009). Rank arithmetic, not a clinical value.
RRF_K = 60
#: How deep each ranking is read before fusion.
FUSION_DEPTH = 50
#: Needs one retrieval accepts: a bound on request size, not a clinical rule.
MAX_NEEDS = 24
#: Characters of one need query.
MAX_QUERY_CHARS = 300
RETRIEVAL_CONTRACT_VERSION = "exact-identity-then-ranked-alternatives/3+condition-fit/1"

#: How a row's recorded applicability relates to this patient's Call 1 condition keys.
CONDITION_APPLICABLE = "applicable"
CONDITION_NOT_RECORDED = "not_recorded"
CONDITION_OTHER = "other_conditions"
CONDITION_NOT_ASSESSED = "not_assessed"
#: Offer order by condition fit; a fallback never precedes a fitting or unrecorded row.
_CONDITION_TIER = {CONDITION_APPLICABLE: 0, CONDITION_NOT_ASSESSED: 0, CONDITION_NOT_RECORDED: 1, CONDITION_OTHER: 2}


def condition_key(value: str) -> str:
    """Identity form of a registry condition key: case and separators only, no word changed."""
    import re

    return "_".join(w for w in re.split(r"[\s_\-]+", str(value or "").casefold()) if w)


class VectorSource(Protocol):
    """Stored registry vectors.

    A source may also compare and rank where it stores the vectors (RegistryVectorStore on a pgvector
    column): `coverage(model=, version=, expected=)` -> {current, stale, missing} counts and
    `rank(model=, version=, expected=, query_vectors=, depth=)` -> (exact cosine top-`depth` per query,
    rows ranked), both over the rows whose vector was embedded from the document version in `expected`
    ({exercise_id: content hash}), or None when it cannot. Then a retrieval reads neither `vectors`
    nor `stored_hashes`; without them the hashes and current vectors are read and ranked here."""

    def vectors(self, *, model: str, version: str = PREPROCESSING_VERSION) -> dict[str, list[float]]: ...

    def stored_hashes(self, *, model: str, version: str = PREPROCESSING_VERSION) -> dict[str, str]:
        """The search-document hash each stored vector was embedded from.

        SILENT-1: a vector is current only while this equals the row's
        `content_sha256`; a stale vector describes a document that no longer
        exists and is never ranked (the row stays reachable by name)."""
        ...


@dataclass(frozen=True)
class RetrievalEligibility:
    """Which registry rows a need may retrieve for this patient.

    `plan_language`: only rows with a stored instruction in that language
    (one of PLAN_LANGUAGES) are eligible, so a candidate can always be
    delivered with its reviewed text. `exclude_ids`: rows the caller has
    already ruled out for this generation. `condition_keywords`: Call 1's
    registry condition keys for this patient; they order the offer by the
    row's recorded applicability (`condition_fit`), they exclude nothing.
    """

    plan_language: str | None = None
    exclude_ids: frozenset[str] = frozenset()
    condition_keywords: frozenset[str] = frozenset()

    def __post_init__(self) -> None:
        object.__setattr__(
            self, "condition_keywords",
            frozenset(k for k in (condition_key(v) for v in self.condition_keywords) if k),
        )

    def condition_fit(self, row: RegistrySearchRow) -> str:
        if not self.condition_keywords:
            return CONDITION_NOT_ASSESSED
        recorded = {condition_key(c) for c in getattr(row, "applicable_conditions", ()) or ()} - {""}
        if not recorded:
            return CONDITION_NOT_RECORDED
        return CONDITION_APPLICABLE if recorded & self.condition_keywords else CONDITION_OTHER

    def admits(self, row: RegistrySearchRow) -> bool:
        if row.exercise_id in self.exclude_ids:
            return False
        if self.plan_language is not None and self.plan_language not in row.instruction_languages:
            return False
        return True


@dataclass(frozen=True)
class RetrievalCandidate:
    exercise_id: str
    canonical_name: str
    rank: int
    rrf_score: float
    vector_rank: int | None
    vector_cosine: float | None
    lexical_rank: int | None
    lexical_share: float | None
    has_verified_video: bool
    identity_match: str | None = None
    condition_fit: str = CONDITION_NOT_ASSESSED

    @property
    def provenance(self) -> tuple[str, ...]:
        return ((self.identity_match,) if self.identity_match else ()) + tuple(
            name for name, rank in (("vector", self.vector_rank), ("lexical", self.lexical_rank))
            if rank is not None
        )

    def as_dict(self) -> dict[str, Any]:
        return {
            "exercise_id": self.exercise_id,
            "rank": self.rank,
            "provenance": list(self.provenance),
            "identity_match": self.identity_match,
            "rrf_score": round(self.rrf_score, 6),
            "vector_rank": self.vector_rank,
            "vector_cosine": None if self.vector_cosine is None else round(self.vector_cosine, 6),
            "lexical_rank": self.lexical_rank,
            "lexical_share": None if self.lexical_share is None else round(self.lexical_share, 6),
            "condition_fit": self.condition_fit,
        }


@dataclass(frozen=True)
class NeedCandidates:
    need_index: int
    query: str
    candidates: tuple[RetrievalCandidate, ...]


@dataclass(frozen=True)
class RetrievalResult:
    needs: tuple[NeedCandidates, ...]
    audit: dict[str, Any] = field(default_factory=dict)

    def candidate_ids(self) -> list[str]:
        return list(dict.fromkeys(c.exercise_id for n in self.needs for c in n.candidates))


def reciprocal_rank_fusion(rankings: list[list[str]], *, k: int = RRF_K) -> dict[str, float]:
    scores: dict[str, float] = {}
    for ranking in rankings:
        for position, identifier in enumerate(ranking, start=1):
            scores[identifier] = scores.get(identifier, 0.0) + 1.0 / (k + position)
    return scores


def _sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


class RegistryRetrievalService:
    def __init__(
        self,
        *,
        rows: RegistryRowSource,
        top_k: int,
        vectors: VectorSource | None = None,
        embedder: EmbeddingProvider | None = None,
        run_sync: Callable[[Callable[[], Any]], Any] | None = None,
    ) -> None:
        if top_k < 1:
            raise ValueError("top_k must be at least 1")
        self._rows = rows
        self._vectors = vectors
        self._embedder = embedder
        self._top_k = top_k
        self._run_sync = run_sync

    async def _in_thread(self, fn: Callable[[], Any]) -> Any:
        if self._run_sync is not None:
            return await self._run_sync(fn)
        from app.core.db_thread import db_in_thread

        return await db_in_thread(fn)

    def _process_current(
        self, model: str, expected: dict[str, str]
    ) -> tuple[list[str], dict[str, list[float]], int]:
        """(ids whose stored vector was embedded from exactly the document read, the vectors) - the
        process path. Each vector is read WITH the hash it was embedded from, in one statement
        (`snapshot`, IA-05): read separately, a refresh committing in between paired an old vector
        with its new hash. An older adapter without `snapshot` keeps its two reads."""
        snapshot = getattr(self._vectors, "snapshot", None)
        if snapshot is not None:
            vectors, stored = snapshot(model=model, version=PREPROCESSING_VERSION)
        else:
            stored = self._vectors.stored_hashes(model=model, version=PREPROCESSING_VERSION)
            vectors = self._vectors.vectors(model=model, version=PREPROCESSING_VERSION)
        present = sum(1 for i in expected if i in stored)
        return [i for i, digest in expected.items() if stored.get(i) == digest], vectors, present

    async def _coverage(self, model: str, expected: dict[str, str]) -> dict[str, int]:
        """Current / stale / missing vectors for the document versions this retrieval read.

        A store with `coverage` compares the versions where they are stored (counts only); otherwise
        the stored hashes are read and compared here."""
        counter = getattr(self._vectors, "coverage", None)

        def compute() -> dict[str, int]:
            if callable(counter):
                counts = counter(model=model, version=PREPROCESSING_VERSION, expected=expected)
                if counts is not None:
                    return dict(counts)
            stored = self._vectors.stored_hashes(model=model, version=PREPROCESSING_VERSION)
            present = sum(1 for i in expected if i in stored)
            current = sum(1 for i, digest in expected.items() if stored.get(i) == digest)
            return {"current": current, "stale": present - current, "missing": len(expected) - present}

        return await self._in_thread(compute)

    async def _rank(
        self, model: str, expected: dict[str, str], queries: list[str], query_vectors: list[list[float]]
    ) -> tuple[list[list[tuple[str, float]]], dict[str, int], str]:
        """Exact cosine ranking per query over the rows whose vector matches the document version read.

        A store with `rank` (RegistryVectorStore on a pgvector column) ranks in one consistent snapshot
        and transfers only the ranking; otherwise the current vectors are read and ranked here.
        Returns (rankings, the current/stale/missing partition OF THE READ THAT RANKED, where it ranked)."""
        ranker = getattr(self._vectors, "rank", None)

        def compute() -> tuple[list[list[tuple[str, float]]], dict[str, int], str]:
            if callable(ranker):
                ranked = ranker(model=model, version=PREPROCESSING_VERSION, expected=expected,
                                query_vectors=query_vectors, depth=FUSION_DEPTH)
                if ranked is not None:
                    rankings, partition = ranked
                    return [list(r) for r in rankings], _partition(partition, expected), "database_exact_cosine"
            ids, stored, present = self._process_current(model, expected)
            partition = {"current": len(ids), "stale": present - len(ids), "missing": len(expected) - present}
            return _exact_cosine(ids, stored, queries, query_vectors), _partition(partition, expected),                 "process_exact_cosine"

        return await self._in_thread(compute)

    async def retrieve(
        self, needs: list[str], *, eligibility: RetrievalEligibility | None = None
    ) -> RetrievalResult:
        eligibility = eligibility or RetrievalEligibility()
        if eligibility.plan_language is not None and eligibility.plan_language not in PLAN_LANGUAGES:
            raise ValueError(f"plan_language must be one of {PLAN_LANGUAGES}")
        queries = [" ".join(str(n).split())[:MAX_QUERY_CHARS] for n in needs][:MAX_NEEDS]
        timings: dict[str, float] = {}
        started = time.monotonic()
        # Resolve stored IDs by indexed SQL first. Older custom row adapters
        # without by_ids remain compatible through their full offerable read.
        by_ids = getattr(self._rows, "by_ids", None)
        direct_rows = await by_ids(list(dict.fromkeys(q for q in queries if q))) if by_ids else []
        direct = {row.exercise_id: row for row in direct_rows if eligibility.admits(row)}
        full_registry_read = not all(not query or query in direct for query in queries)
        all_rows = await self._rows.rows() if full_registry_read else direct_rows
        eligible = [row for row in all_rows if eligibility.admits(row)]
        row_by_id = {row.exercise_id: row for row in eligible}
        fit = {row.exercise_id: eligibility.condition_fit(row) for row in eligible}
        applicable_ids = sorted(i for i, f in fit.items() if f == CONDITION_APPLICABLE)
        exact_ids = [[query] if query in row_by_id else [] for query in queries]
        identities: dict[str, list[str]] = {}
        for row in eligible:
            for label in row.labels():
                identities.setdefault(" ".join(label.split()).casefold(), []).append(row.exercise_id)
        exact_names = [sorted(set(identities.get(query.casefold(), []))) if query else [] for query in queries]
        exact = [ids or names for ids, names in zip(exact_ids, exact_names)]
        # FIT-1: every query that is not a stored id is ranked by meaning, the
        # name-identified ones included: their alternatives fill the offer.
        unresolved = [i for i, query in enumerate(queries) if query and not exact_ids[i]]
        timings["rows_ms"] = round((time.monotonic() - started) * 1000, 1)

        # Lexical: the registry's own identity words in four languages.
        lexical_started = time.monotonic()
        index = TaskPhraseIndex(
            [frozenset(w for label in row.labels() for w in identity_words(label)) for row in eligible]
        )
        lexical: list[list[tuple[str, float]]] = []
        for query in queries:
            shares = index.shares(query) if query else {}
            ranked = sorted(
                ((p, s) for p, s in shares.items() if s > 0),
                key=lambda item: (-item[1], eligible[item[0]].exercise_id),
            )
            lexical.append([(eligible[p].exercise_id, s) for p, s in ranked[:FUSION_DEPTH]])
        timings["lexical_ms"] = round((time.monotonic() - lexical_started) * 1000, 1)

        # Vector: exact cosine over every eligible row with a stored vector.
        vector_state = "not_configured" if unresolved else "not_needed_exact_identity"
        embedding_queries = 0
        vector_index_inspected = False
        vector_ranking: str | None = None
        vector: list[list[tuple[str, float]]] = [[] for _ in queries]
        # The same meaning ranking over only the rows recorded for this
        # patient's conditions, so none of them is lost below FUSION_DEPTH.
        vector_applicable: list[list[tuple[str, float]]] = [[] for _ in queries]
        embedding_refusals: dict[int, str] = {}
        rows_with_vectors = 0
        rows_with_stale_vector = 0
        rows_without_vector = len(eligible)
        model = getattr(self._embedder, "model", None)
        if self._embedder is not None and self._vectors is not None and unresolved:
            try:
                vector_started = time.monotonic()
                # The document version this retrieval read for every eligible row: a vector is
                # current only while it was embedded from exactly that document (SILENT-1).
                expected = {row.exercise_id: content_sha256(row) for row in eligible}
                counts = await self._coverage(model, expected)
                vector_index_inspected = True
                timings["vector_index_read_ms"] = round((time.monotonic() - vector_started) * 1000, 1)
                rows_with_vectors = counts["current"]
                rows_with_stale_vector = counts["stale"]
                rows_without_vector = counts["missing"]
                if not rows_with_vectors:
                    vector_state = (
                        "only_stale_vectors_for_model" if rows_with_stale_vector else "no_stored_vectors_for_model"
                    )
                else:
                    embed_started = time.monotonic()
                    # THE ONLY TEXT THAT LEAVES THE SERVER: the need queries.
                    # Share only identical normalized query work within this
                    # retrieval. Keep every need and its attribution separate;
                    # similar wording is not proof of clinical equivalence.
                    # Egress guard (audit 2026-10-10): a need carrying an identifier
                    # shape or the patient's record name never reaches the embedding
                    # provider; that need is ranked lexically and its reason code kept.
                    from app.core.outbound_query_guard import identifier_reason

                    for position in unresolved:
                        reason = identifier_reason(queries[position])
                        if reason is not None:
                            embedding_refusals[position] = reason
                    unique_queries = list(dict.fromkeys(
                        queries[i] for i in unresolved if i not in embedding_refusals
                    ))
                    embedding_queries = len(unique_queries)
                    if embedding_refusals:
                        logger.warning(
                            "outbound_query_refused source=embedding needs=%d reasons=%s",
                            len(embedding_refusals), sorted(set(embedding_refusals.values())),
                        )
                    query_vectors = await self._embedder.embed(
                        unique_queries, purpose=QUERY_EMBEDDING_PURPOSE
                    ) if unique_queries else []
                    timings["query_embedding_ms"] = round((time.monotonic() - embed_started) * 1000, 1)
                    search_started = time.monotonic()
                    ranked_unique, ranked_partition, vector_ranking = await self._rank(
                        model, expected, unique_queries, query_vectors
                    )
                    # The audit states the partition of the read that ranked, never one count adjusted
                    # by another read's (A2: a vector filled in between made stale = -1).
                    rows_with_vectors = ranked_partition["current"]
                    rows_with_stale_vector = ranked_partition["stale"]
                    rows_without_vector = ranked_partition["missing"]
                    by_query = dict(zip(unique_queries, ranked_unique))
                    for position in unresolved:
                        if position not in embedding_refusals:
                            vector[position] = list(by_query[queries[position]])
                    if applicable_ids and unique_queries:
                        ranked_fit, _, _ = await self._rank(
                            model, {i: expected[i] for i in applicable_ids}, unique_queries, query_vectors
                        )
                        by_query_fit = dict(zip(unique_queries, ranked_fit))
                        for position in unresolved:
                            if position not in embedding_refusals:
                                vector_applicable[position] = list(by_query_fit[queries[position]])
                    timings["vector_search_ms"] = round((time.monotonic() - search_started) * 1000, 1)
                    # Every eligible row ranked by meaning, or the gap is named.
                    vector_state = "searched" if rows_with_vectors == len(eligible) else "searched_partial"
                    if not unique_queries:
                        vector_state = "egress_refused"  # every unresolved need was refused
            except Exception as exc:  # noqa: BLE001 - lexical-only, disclosed in the audit
                vector_state = f"unavailable:{type(exc).__name__}"
                vector = [[] for _ in queries]
                vector_applicable = [[] for _ in queries]
                logger.warning("registry_retrieval_vector_unavailable reason=%s", type(exc).__name__)

        by_id = {row.exercise_id: row for row in eligible}
        results: list[NeedCandidates] = []
        for need_index, query in enumerate(queries):
            vec_ranked = [i for i, _ in vector[need_index]]
            lex_ranked = [i for i, _ in lexical[need_index]]
            fused = reciprocal_rank_fusion([r for r in (vec_ranked, lex_ranked) if r])
            # The meaning ranking orders; lexical rows the vector arm did not list follow it (a row with no
            # stored vector stays reachable). Lexical-only when no vector ranking exists. Measured 2026-10-05
            # (44 offline judged needs, not clinical validation): fusing by RRF demoted the vector arm's first row
            # below rows both arms listed; vector-first beat every RRF weighting at every k.
            # FIT-1: a stored id leads its need; a maintained-name match leads
            # within its condition tier; ranked alternatives fill up to top_k.
            # REG-1: fitting rows first, unrecorded next, other-condition rows
            # only where those cannot fill the need (stable within each tier).
            leading = exact_ids[need_index]
            ranked = [i for i in dict.fromkeys(
                [*exact_names[need_index], *(i for i, _ in vector_applicable[need_index]), *vec_ranked, *lex_ranked]
            ) if i not in leading]
            order = (leading + sorted(ranked, key=lambda i: (
                _CONDITION_TIER[fit[i]],
                # REG-3: a row that records no safety metadata follows one that does.
                by_id[i].safety_metadata_recorded is False,
            )))[: self._top_k]
            vec_pos = {i: n for n, i in enumerate(vec_ranked, start=1)}
            lex_pos = {i: n for n, i in enumerate(lex_ranked, start=1)}
            cosine = dict(vector[need_index])
            share = dict(lexical[need_index])
            results.append(NeedCandidates(
                need_index=need_index,
                query=query,
                candidates=tuple(
                    RetrievalCandidate(
                        exercise_id=i,
                        canonical_name=by_id[i].canonical_name,
                        rank=rank,
                        rrf_score=fused.get(i, 0.0),
                        vector_rank=vec_pos.get(i),
                        vector_cosine=cosine.get(i),
                        lexical_rank=lex_pos.get(i),
                        lexical_share=share.get(i),
                        has_verified_video=by_id[i].has_verified_video,
                        identity_match=(
                            "exact_id" if i in exact_ids[need_index] else
                            "exact_maintained_identity" if i in exact_names[need_index] else None
                        ),
                        condition_fit=fit[i],
                    )
                    for rank, i in enumerate(order, start=1)
                ),
            ))
        timings["total_ms"] = round((time.monotonic() - started) * 1000, 1)
        audit = {
            "scope": "registry_semantic_retrieval",
            "scores_are_confidence": False,
            "clinical_fit_assessed": False,
            "needs": len(queries),
            "needs_dropped_over_limit": max(0, len(needs) - MAX_NEEDS),
            "registry_rows": len(all_rows) if full_registry_read else None,
            "registry_read_scope": "all_offerable" if full_registry_read else "exact_ids_only",
            "retrieval_contract_version": RETRIEVAL_CONTRACT_VERSION,
            "semantic_queries": len(unresolved),
            "embedding_queries": embedding_queries,
            "eligible_rows": len(eligible),
            "vector_index_inspected": vector_index_inspected,
            "rows_with_vectors": rows_with_vectors if vector_index_inspected else None,
            "rows_with_stale_vector": rows_with_stale_vector if vector_index_inspected else None,
            "rows_without_vector": rows_without_vector if vector_index_inspected else None,
            "plan_language": eligibility.plan_language,
            "embedding_model": model,
            "preprocessing_version": PREPROCESSING_VERSION,
            "vector_state": vector_state,
            # Needs kept off the embedding request by the egress guard: index + reason code only.
            "embedding_egress_refused": [
                {"need_index": i, "reason": r} for i, r in sorted(embedding_refusals.items())
            ],
            # Where the exact cosine ran: in PostgreSQL over the eligible ids (no vector transfer) or
            # in this process over every current vector read from the store. The ranking is the same.
            "vector_ranking": vector_ranking,
            "top_k": self._top_k,
            # REG-1: how the offer relates to this patient's Call 1 condition keys.
            "condition_fit": {
                "assessed": bool(eligibility.condition_keywords),
                "case_condition_keys": len(eligibility.condition_keywords),
                "eligible_rows_by_fit": {
                    key: sum(1 for f in fit.values() if f == key)
                    for key in (CONDITION_APPLICABLE, CONDITION_NOT_RECORDED, CONDITION_OTHER, CONDITION_NOT_ASSESSED)
                },
                # Rows recorded only for other conditions, offered to fill a need: disclosed.
                "other_condition_fallback": [
                    {"need_index": n.need_index, "exercise_id": c.exercise_id}
                    for n in results for c in n.candidates if c.condition_fit == CONDITION_OTHER
                ],
            },
            "ranking": {"method": "exact_identity_then_vector_cosine_then_lexical_by_condition_fit", "depth": FUSION_DEPTH,
                        "rrf_score": "audit only, k=%d; it does not order" % RRF_K},
            # Identifiers, ranks and scores only: a query is case-derived text,
            # so the audit keeps its hash, never the words.
            "per_need": [
                {
                    "need_index": n.need_index,
                    "query_sha256_16": _sha(n.query),
                    "exact_identity_matches": len(exact[n.need_index]),
                    "lookup_route": ("empty_query" if not n.query else "exact_id" if exact_ids[n.need_index] else
                        "exact_maintained_identity" if exact_names[n.need_index] else
                        "semantic" if vector[n.need_index] else "lexical_fallback"),
                    "candidates": [c.as_dict() for c in n.candidates],
                }
                for n in results
            ],
            "timings_ms": timings,
        }
        logger.info(
            "registry_retrieval_read %s",
            json.dumps({k: v for k, v in audit.items() if k != "per_need"}, sort_keys=True, separators=(",", ":")),
        )
        return RetrievalResult(needs=tuple(results), audit=audit)


async def retrieve_registry_by_need(
    service: RegistryRetrievalService,
    needs: list[dict[str, Any]],
    *,
    plan_language: str | None,
    load_rows: Callable[[list[str]], Any],
    provider_state: str | None = None,
    identity: Any = None,
    condition_keywords: Any = (),
) -> dict[str, Any]:
    """The wired retrieval (SPEC-ORCHESTRATOR): Call 1's needs -> candidates per need.

    `needs` are Call 1's `retrieval_needs` rows ({need_id, query, origin_ids}).
    The service ranks every eligible row for each query; only the candidates'
    full registry rows are then loaded (`load_rows(ids) -> {id: RegistryExercise}`),
    never the registry. A candidate whose full row is not offerable any more is
    dropped and named in the audit. `provider_state` discloses why the vector
    arm could not run (no embedding provider), beside the service's own
    `vector_state`. `condition_keywords` are Call 1's registry condition keys
    for this patient (REG-1): each candidate carries its `condition_fit`.

    Returns {"needs": [{need_id, query, origin_ids, candidates: [{exercise_id,
    rank, condition_fit}]}], "exercises": [RegistryExercise, ...], "audit": {...}}.
    Scores never leave the audit: Call 2 receives ranks only.
    """
    result = await service.retrieve(
        [str(need.get("query") or "") for need in needs],
        eligibility=RetrievalEligibility(
            plan_language=plan_language,
            condition_keywords=frozenset(str(k) for k in condition_keywords or () if str(k).strip()),
        ),
    )
    ids = result.candidate_ids()
    rows = dict(await load_rows(ids)) if ids else {}
    out_needs: list[dict[str, Any]] = []
    for need, found in zip(needs, result.needs):
        out_needs.append({
            **{key: need[key] for key in ("parent_need_id", "component_id", "restrictions") if key in need},
            "need_id": str(need.get("need_id") or ""),
            "query": found.query,
            "origin_ids": [str(v) for v in need.get("origin_ids") or []],
            "candidates": [
                {"exercise_id": c.exercise_id, "rank": c.rank, "condition_fit": c.condition_fit}
                for c in found.candidates
                if c.exercise_id in rows
            ],
        })
    audit = dict(result.audit)
    audit["per_need"] = [
        {**row, "need_id": out_needs[index]["need_id"],
         "restriction_handling": "author_verifier_context_not_clinical_filter",
         "restriction_count": len(out_needs[index].get("restrictions") or [])}
        if index < len(out_needs) else row
        for index, row in enumerate(audit.get("per_need") or [])
    ]
    audit["candidates_not_offerable"] = sorted(i for i in ids if i not in rows)
    if callable(identity):
        identity = identity()
    if identity is not None:
        audit["registry_identity"] = registry_identity_audit(
            identity, [str(need.get("query") or "") for need in needs],
            [c["exercise_id"] for need in out_needs for c in need["candidates"]],
        )
    if provider_state:
        audit["embedding_provider_state"] = provider_state
    coverage = semantic_coverage(audit)
    if not coverage["complete"]:
        # SILENT-1: a generation searched without (complete) meaning ranking is
        # the operator's to repair; the doctor's finding is raised by the
        # pipeline (registry_orchestration.retrieval_condition_findings).
        from app.features.plan_generation.application.operator_alert import operator_alert

        operator_alert(
            "REGISTRY_SEMANTIC_SEARCH_DEGRADED",
            scope="generation",
            vector_state=_alert_code(str(audit.get("vector_state") or "unknown")),
            provider_state=_alert_code(provider_state or "-"),
            eligible_rows=int(audit.get("eligible_rows") or 0),
            rows_with_vectors=int(audit.get("rows_with_vectors") or 0),
            rows_with_stale_vector=int(audit.get("rows_with_stale_vector") or 0),
            needs_by_name_only=coverage["needs_by_name_only"],
        )
    return {
        "needs": out_needs,
        "exercises": [rows[i] for i in ids if i in rows],
        "audit": audit,
    }


def registry_identity_audit(identity: Any, queries: list[str], offered: list[str]) -> dict[str, Any]:
    """RC-031 disclosure: what the identity rule withheld and which offered rows
    share their name with another population's row at a different safety level.

    Registry identifiers, specialties and levels only; a need query is
    case-derived text and appears only as its index.
    """
    from app.core.registry_identity import name_key

    withheld = list(identity.withheld)
    named = []
    for index, query in enumerate(queries):
        key = name_key(query)
        hit = sorted(i for g in withheld if g.name_key == key for i, _ in g.members) if key else []
        if hit:
            named.append({"need_index": index, "exercise_ids": hit})
    variants = []
    for exercise_id in dict.fromkeys(offered):
        others = identity.variants_of(exercise_id)
        if others:
            own = next(r for r in identity.by_name[identity.name_of[exercise_id]] if r[0] == exercise_id)
            variants.append({
                "exercise_id": exercise_id, "specialty": own[1], "safety_level": own[2], "variants": others,
            })
    named_ids = {i for row in named for i in row["exercise_ids"]} | {
        i for v in variants for i in (v["exercise_id"], *(o["exercise_id"] for o in v["variants"]))
    }
    return {
        "rule": "same_specialty_name_with_different_safety_level_withheld",
        "canonical_names": {i: identity.canonical_name.get(i, "") for i in sorted(named_ids)},
        "withheld_conflict_groups": [g.as_dict() for g in withheld],
        "needs_naming_withheld_group": named,
        "offered_with_other_population_variants": variants,
    }


def _alert_code(value: str) -> str:
    return "".join(ch if (ch.isalnum() or ch in "_:-.") else "_" for ch in value)[:80]


def _partition(counts: Any, expected: dict[str, str]) -> dict[str, int]:
    """The current/stale/missing vector partition of one read, refused unless it is a partition: every
    count a non-negative integer and together exactly the rows the retrieval asked about (A2)."""
    if not isinstance(counts, dict) or set(counts) != {"current", "stale", "missing"}:
        raise ValueError(f"vector store returned no current/stale/missing partition: {counts!r}")
    out = {k: counts[k] for k in ("current", "stale", "missing")}
    if any(type(v) is not int or v < 0 for v in out.values()) or sum(out.values()) != len(expected):
        raise ValueError(f"vector partition {out} is not a partition of {len(expected)} rows")
    return out

def _exact_cosine(
    ids: list[str],
    stored: dict[str, list[float]],
    queries: list[str],
    query_vectors: list[list[float]],
) -> list[list[tuple[str, float]]]:
    import numpy as np

    ids = sorted(ids)  # ties resolve by exercise_id (stable sort below)
    matrix = np.asarray([stored[i] for i in ids], dtype=np.float64)
    norms = np.linalg.norm(matrix, axis=1)
    norms[norms == 0] = 1.0
    matrix = matrix / norms[:, None]
    out: list[list[tuple[str, float]]] = []
    supplied = iter(query_vectors)
    for query in queries:
        if not query:
            out.append([])
            continue
        q = np.asarray(next(supplied), dtype=np.float64)
        if q.shape[0] != matrix.shape[1]:
            raise ValueError(f"query vector has {q.shape[0]} dims; stored vectors have {matrix.shape[1]}")
        norm = np.linalg.norm(q)
        scores = matrix @ (q / norm if norm else q)
        top = np.argsort(-scores, kind="stable")[:FUSION_DEPTH]
        out.append([(ids[p], float(scores[p])) for p in top])
    return out
